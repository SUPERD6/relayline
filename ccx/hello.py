"""Experimental Windows Hello grant verifier. Only the manual 'try' command prompts."""
from __future__ import annotations

import argparse
import base64
import json
import math
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time
import unicodedata

from .config import load_config
from .grants import VERIFIED

NAME = "hello:uvc"
MIN_BUILD = 22000
MAX_SUMMARY = 512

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

    // Charge PowerShell startup and compilation to the same budget, then use a monotonic clock.
    static long Deadline(double waitSeconds) {
        DateTime start = Process.GetCurrentProcess().StartTime.ToUniversalTime();
        double elapsed = Math.Max(0, (DateTime.UtcNow - start).TotalSeconds);
        return Stopwatch.GetTimestamp() + (long)((waitSeconds - elapsed) * Stopwatch.Frequency);
    }

    static string Wait<T>(IAsyncOperation<T> operation, bool pumpWindow, long deadline) {
        while (true) {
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
        using (Form owner = new Form()) {
            owner.Text = "ccx - Windows Hello";
            owner.StartPosition = FormStartPosition.CenterScreen;
            owner.Width = 320;
            owner.Height = 80;
            owner.ControlBox = false;
            owner.Show();
            owner.Activate();
            SetForegroundWindow(owner.Handle);
            IAsyncOperation<UserConsentVerificationResult> operation;
            if (Stopwatch.GetTimestamp() >= deadline) throw new TimeoutException();
            factory.RequestVerificationForWindowAsync(owner.Handle, message, ref iid, out operation);
            return Wait(operation, true, deadline);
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
    return match[1].decode("ascii") if match else "error:response"


class HelloVerifier:
    name = NAME

    def __init__(self, *, argv=None, timeout=60.0):
        self.argv = argv
        self.timeout = timeout

    def __call__(self, summary: str) -> str:
        if not isinstance(summary, str) or not 0 < len(summary) <= MAX_SUMMARY:
            return "error:summary"
        if any(unicodedata.category(ch) in {"Cc", "Cf", "Zl", "Zp"} for ch in summary):
            return "error:summary"
        word = run_script("verify", summary, argv=self.argv, timeout=self.timeout)
        if word == "Verified":
            return VERIFIED
        return word if word.startswith("error:") else f"hello:{word}"


def _enabled(cfg: dict) -> bool:
    security = cfg.get("security")
    return isinstance(security, dict) and security.get("hello_verifier") is True


def _system(*, argv=None, platform=None, build=None) -> tuple[bool, str]:
    if (sys.platform if platform is None else platform) != "win32":
        return False, "not_windows"
    if (sys.getwindowsversion().build if build is None else build) < MIN_BUILD:
        return False, "old_windows"
    word = run_script("check", "", argv=argv)
    if word == "Available":
        return True, "available"
    return False, word if word.startswith("error:") else f"hello:{word}"


def availability(cfg: dict, *, argv=None, platform=None, build=None) -> tuple[bool, str]:
    if not _enabled(cfg):
        return False, "off"
    return _system(argv=argv, platform=platform, build=build)


def verifier_for(cfg: dict, *, argv=None, platform=None, build=None) -> HelloVerifier | None:
    ok, _ = availability(cfg, argv=argv, platform=platform, build=build)
    return HelloVerifier(argv=argv) if ok else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("check", "try"))
    mode = parser.parse_args().mode
    ok, why = _system()
    if mode == "check":
        print(json.dumps({"switch": _enabled(load_config()), "available": ok, "why": why}))
        return 0 if ok else 1
    answer = HelloVerifier()("ccx test: approving this does nothing") if ok else why
    print(answer)
    return 0 if answer == VERIFIED else 1


if __name__ == "__main__":
    sys.exit(main())
