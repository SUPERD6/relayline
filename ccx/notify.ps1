param([Parameter(Mandatory=$true)][string]$AppId, [Parameter(Mandatory=$true)][string]$Line)
$ErrorActionPreference = 'Stop'
[void][Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
[void][Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime]
$xml = [Windows.Data.Xml.Dom.XmlDocument]::new()
$xml.LoadXml('<toast><visual><binding template="ToastGeneric"><text/></binding></visual><audio silent="true"/></toast>')
$xml.SelectSingleNode('//text').InnerText = "ccx - $Line"
$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
# $AppId comes from ccx/notify_desktop.py (WINDOWS_APP_ID), the one place it is defined.
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($AppId).Show($toast)
