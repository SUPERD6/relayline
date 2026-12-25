"""Windows Hello through a fixed PowerShell script: is the person there, and do they agree to one line of text. Only
ccx/personcheck.py uses this."""
from __future__ import annotations

import base64
import json
import math
import os
import re
import secrets
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

NAME = "hello:uvc"
MIN_BUILD = 22000
ANSWER_S = 60               # how long a yes counts; also in SCRIPT and NOTE
# Windows leaves its window open after ccx has given up (seen on Windows 11), and nothing outside can close it
NOTE = " · 1 分钟内有效，过时点取消 / valid for 1 minute, then Cancel"
MAX_SUMMARY = 512 - len(NOTE)
VERIFIED = "verified"       # the word ccx/grants.py takes as a yes

# PowerShell 5.1 can pass the system WinRT metadata to csc via CompilerParameters.
# -ReferencedAssemblies would try to load the .winmd files as ordinary assemblies.
SCRIPT = r"""
$ErrorActionPreference = 'Stop'
try {
    $bytes = [Convert]::FromBase64String([Console]::ReadLine())
    $request = ConvertFrom-Json -InputObject ([Text.Encoding]::UTF8.GetString($bytes))
    $runtime = [Reflection.Assembly]::Load('System.Runtime, Version=4.0.0.0, Culture=neutral, PublicKeyToken=b03f5f7f11d50a3a')
    $metadata = "$env:SystemRoot\System32\WinMetadata"
    $compiler = New-Object System.CodeDom.Compiler.CompilerParameters
    $compiler.GenerateInMemory = $true
    $compiler.ReferencedAssemblies.AddRange([string[]]@(
        'System.dll', 'System.Windows.Forms.dll', 'System.Drawing.dll', $runtime.Location,
        "$metadata\Windows.Foundation.winmd", "$metadata\Windows.Security.winmd"
    ))
    Add-Type -CompilerParameters $compiler -TypeDefinition '
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;
using Windows.Foundation;
using Windows.Security.Credentials.UI;

public static class Hello {
    // Windows SDK, UserConsentVerifierInterop.h. COM failures throw before we use the out value.
    [ComImport, Guid("39E050C3-4E74-441A-8DC0-B81104DF949C"), InterfaceType(ComInterfaceType.InterfaceIsIInspectable)]
    interface IUserConsentVerifierInterop {
        void RequestVerificationForWindowAsync(IntPtr hwnd, [MarshalAs(UnmanagedType.HString)] string message,
            ref Guid iid, out IAsyncOperation<UserConsentVerificationResult> operation);
    }

    [DllImport("combase.dll", PreserveSig = false)]
    static extern void RoGetActivationFactory([MarshalAs(UnmanagedType.HString)] string className,
        ref Guid iid, out IUserConsentVerifierInterop factory);

    [DllImport("user32.dll")]
    static extern bool SetForegroundWindow(IntPtr hwnd);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern IntPtr FindWindowEx(IntPtr parent, IntPtr after, string className, string title);

    [DllImport("user32.dll")]
    static extern bool IsWindowVisible(IntPtr hwnd);

    [DllImport("user32.dll")]
    static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint process);

    // Is a window like the one we are about to ask for open already: left from an earlier question, or of another program?
    // A new one would come up behind it, and the person would answer the old one.
    static bool AnotherIsOpen() {
        List<uint> brokers = new List<uint>();
        foreach (Process p in Process.GetProcessesByName("CredentialUIBroker")) brokers.Add((uint)p.Id);
        IntPtr hwnd = IntPtr.Zero;
        for (int i = 0; brokers.Count > 0 && i < 20000; i++) {    // an end, as windows may change places meanwhile
            hwnd = FindWindowEx(IntPtr.Zero, hwnd, null, null);
            if (hwnd == IntPtr.Zero) break;
            uint process;
            GetWindowThreadProcessId(hwnd, out process);
            if (brokers.Contains(process) && IsWindowVisible(hwnd)) return true;
        }
        return false;
    }

    // Charge PowerShell startup and compilation to the same budget, then use a monotonic clock.
    static long Deadline(double waitSeconds) {
        DateTime start = Process.GetCurrentProcess().StartTime.ToUniversalTime();
        double elapsed = Math.Max(0, (DateTime.UtcNow - start).TotalSeconds);
        return Stopwatch.GetTimestamp() + (long)((waitSeconds - elapsed) * Stopwatch.Frequency);
    }

    static string Wait<T>(IAsyncOperation<T> operation, bool pumpWindow, long deadline) {
        while (true) {
            // Before the status: an answer that comes too late is none.
            if (Stopwatch.GetTimestamp() >= deadline) {
                operation.Cancel();
                throw new TimeoutException();
            }
            if (operation.Status != AsyncStatus.Started) break;
            if (pumpWindow) Application.DoEvents();
            Thread.Sleep(25);
        }
        if (operation.Status != AsyncStatus.Completed)
            throw new InvalidOperationException(operation.Status.ToString(), operation.ErrorCode);
        return operation.GetResults().ToString();
    }

    public static string Check(double waitSeconds) {
        long deadline = Deadline(waitSeconds);
        return Wait(UserConsentVerifier.CheckAvailabilityAsync(), false, deadline);
    }

    // Windows SDK 10.0.26100.0, winrt/windows.security.credentials.ui.h
    static readonly Guid ResultIID = new Guid("fd596ffd-2318-558f-9dbe-d21df43764a5");

    static IUserConsentVerifierInterop Factory() {
        Guid interop = typeof(IUserConsentVerifierInterop).GUID;
        IUserConsentVerifierInterop factory;
        RoGetActivationFactory("Windows.Security.Credentials.UI.UserConsentVerifier", ref interop, out factory);
        if (factory == null || typeof(IAsyncOperation<UserConsentVerificationResult>).GUID != ResultIID)
            throw new InvalidOperationException("Unexpected Windows Hello interface");
        return factory;
    }

    public static void Compile() {
        Factory();  // Exercise activation and IID only, without opening a window.
    }

    public static string Verify(string message, double waitSeconds) {
        long deadline = Deadline(waitSeconds);
        IUserConsentVerifierInterop factory = Factory();
        Guid iid = ResultIID;
        if (AnotherIsOpen()) return "AnotherIsOpen";
        using (Form owner = new Form()) {
            // Windows needs a window to put its own in front of. This one is seen only as an icon in the taskbar, for
            // when Windows does not let it come to the front.
            owner.Text = "ccx - Windows Hello";
            owner.StartPosition = FormStartPosition.CenterScreen;
            owner.FormBorderStyle = FormBorderStyle.None;
            owner.Size = new System.Drawing.Size(1, 1);
            owner.Opacity = 0;
            owner.Show();
            owner.Activate();
            SetForegroundWindow(owner.Handle);
            IAsyncOperation<UserConsentVerificationResult> operation;
            if (Stopwatch.GetTimestamp() >= deadline) throw new TimeoutException();
            factory.RequestVerificationForWindowAsync(owner.Handle, message, ref iid, out operation);
            return Wait(operation, true, Math.Min(deadline, Stopwatch.GetTimestamp() + 60 * Stopwatch.Frequency));
        }
    }
}
'
    switch -CaseSensitive ($request.mode) {
        'compile' { [Hello]::Compile(); $word = 'Compiled' }
        'check'   { $word = [Hello]::Check($request.wait_s) }
        'verify'  { $word = [Hello]::Verify($request.message, $request.wait_s) }
        default   { throw 'Unknown mode' }
    }
    [Console]::WriteLine("ccx-hello $($request.nonce) $word")
} catch {
    if ($_.Exception.GetBaseException() -is [TimeoutException]) {
        [Console]::WriteLine("ccx-hello $($request.nonce) TimedOut")
        exit 0
    }
    [Console]::Error.WriteLine($_.Exception.ToString())
    exit 1
}
"""


def powershell_path() -> str:
    root = Path(os.environ.get("SystemRoot", ""))
    if not root.is_absolute():
        raise OSError("Missing or relative SystemRoot")
    return str(root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")


def run_script(mode: str, message: str, *, argv=None, timeout=60.0) -> str:
    """Send data only through stdin. Match one complete response, including its per-call nonce."""
    nonce = secrets.token_hex(16)
    # Leave time for WinRT to cancel the dialog before the outer process timeout.
    wait_s = timeout - min(3.0, timeout / 2)
    if not math.isfinite(timeout) or not 0 < wait_s < timeout:
        return "error:timeout"
    request = {"mode": mode, "nonce": nonce, "message": message, "wait_s": wait_s}
    encoded = base64.b64encode(SCRIPT.encode("utf-16-le")).decode("ascii")
    try:
        line = base64.b64encode(json.dumps(request, ensure_ascii=False).encode("utf-8")) + b"\n"
        cmd = [*(argv or [powershell_path()]), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
               "-EncodedCommand", encoded]
        start = time.monotonic()
        # run() kills and waits for its own child on timeout. Include process startup in the final deadline.
        # Pass the environment explicitly so Windows preserves empty values instead of unsetting them.
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        result = subprocess.run(cmd, input=line, capture_output=True, timeout=timeout, env=os.environ.copy(),
                                creationflags=flags)
    except subprocess.TimeoutExpired:
        return "error:timeout"
    except (OSError, ValueError) as exc:
        return f"error:{type(exc).__name__}"
    if time.monotonic() - start > timeout:
        return "error:timeout"
    if result.returncode:
        return f"error:exit{result.returncode}"
    match = re.fullmatch(rb"ccx-hello " + nonce.encode("ascii") + rb" ([A-Za-z]{1,64})(?:\r?\n)?", result.stdout)
    word = match[1].decode("ascii") if match else "error:response"
    return "error:timeout" if word == "TimedOut" else word


class HelloVerifier:
    name = NAME

    def __init__(self, *, argv=None, timeout=ANSWER_S + 15.0):      # PowerShell takes a few seconds to start
        self.argv = argv
        self.timeout = timeout

    def __call__(self, summary: str) -> str:
        if not isinstance(summary, str) or not 0 < len(summary) <= MAX_SUMMARY:
            return "error:summary"
        if any(unicodedata.category(ch) in {"Cc", "Cf", "Zl", "Zp"} for ch in summary):
            return "error:summary"
        word = run_script("verify", summary + NOTE, argv=self.argv, timeout=self.timeout)
        if word == "Verified":
            return VERIFIED
        return word if word.startswith("error:") else f"hello:{word}"
