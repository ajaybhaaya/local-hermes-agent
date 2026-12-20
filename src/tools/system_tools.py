"""Module 1: Windows System Settings, Hardware Toggles & OS Gestures."""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Literal, Optional

import psutil
import pyautogui
from pydantic import BaseModel, Field

from src.config import CONFIG
from src.tool_registry import REGISTRY, ToolResult


def _run_ps(script: str, timeout: int = 20) -> tuple[int, str, str]:
    """Execute a PowerShell script cleanly on Windows 11."""
    proc = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            script,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def _winrt_radio_ps(kind: str, desired: str) -> str:
    """PowerShell WinRT Radio control script for Bluetooth or WiFi."""
    action_block = ""
    if desired in ("on", "off"):
        target_state = "On" if desired == "on" else "Off"
        action_block = f"""
        $null = AwaitOp ($r.SetStateAsync([Windows.Devices.Radios.RadioState]::{target_state})) ([Windows.Devices.Radios.RadioAccessStatus])
        Start-Sleep -Milliseconds 500
        """
    return f"""
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {{ $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' }})[0]
function AwaitOp($WinRtTask, $ResultType) {{
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}}
[Windows.Devices.Radios.Radio, Windows.System.Devices, ContentType=WindowsRuntime] | Out-Null
$access = AwaitOp ([Windows.Devices.Radios.Radio]::RequestAccessAsync()) ([Windows.Devices.Radios.RadioAccessStatus])
$radios = AwaitOp ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]])
$target = $radios | Where-Object {{ $_.Kind -eq '{kind}' }} | Select-Object -First 1
if (-not $target) {{
    Write-Output "NOT_FOUND"
    exit 2
}}
$r = $target
{action_block}
Write-Output ("STATE:" + $r.State.ToString() + "|NAME:" + $r.Name + "|ACCESS:" + $access.ToString())
"""


# ---------------------------------------------------------------------------
# 1. Bluetooth Control
# ---------------------------------------------------------------------------
class BluetoothArgs(BaseModel):
    action: Literal["on", "off", "status"] = Field(
        description="Turn Windows Bluetooth 'on', 'off', or check 'status'."
    )


@REGISTRY.register(
    name="control_bluetooth",
    description="Turn Windows 11 Bluetooth ON or OFF, or check its current state.",
    category="system",
    args_schema=BluetoothArgs,
)
def control_bluetooth(args: BluetoothArgs) -> ToolResult:
    code, out, err = _run_ps(_winrt_radio_ps("Bluetooth", args.action))
    if "NOT_FOUND" in out or code != 0:
        return ToolResult(
            ok=False,
            summary="No Bluetooth radio adapter found or WinRT access denied.",
            error=err or out,
        )
    state = "Unknown"
    for part in out.split("|"):
        if part.startswith("STATE:"):
            state = part.split(":", 1)[1]
    verified = (
        args.action == "status"
        or (args.action == "on" and state.lower() == "on")
        or (args.action == "off" and state.lower() == "off")
    )
    return ToolResult(
        ok=verified,
        summary=f"Bluetooth state is now: {state} (requested: {args.action}).",
        data={"state": state, "raw": out},
        error=None if verified else f"Requested {args.action}, observed {state}.",
    )


# ---------------------------------------------------------------------------
# 2. Wi-Fi Control
# ---------------------------------------------------------------------------
class WifiArgs(BaseModel):
    action: Literal["on", "off", "status", "list"] = Field(
        description="Turn Wi-Fi 'on', 'off', check 'status', or 'list' nearby networks."
    )


@REGISTRY.register(
    name="control_wifi",
    description="Turn Windows 11 Wi-Fi ON or OFF, check connection status, or list available Wi-Fi networks.",
    category="system",
    args_schema=WifiArgs,
)
def control_wifi(args: WifiArgs) -> ToolResult:
    if args.action == "list":
        code, out, err = _run_ps("netsh wlan show networks mode=bssid")
        return ToolResult(
            ok=(code == 0),
            summary="Listed nearby Wi-Fi networks." if code == 0 else "Failed to list Wi-Fi networks.",
            data={"networks": out[:3000]},
            error=err if code != 0 else None,
        )

    code, out, err = _run_ps(_winrt_radio_ps("WiFi", args.action))
    state = "Unknown"
    for part in out.split("|"):
        if part.startswith("STATE:"):
            state = part.split(":", 1)[1]

    _, net_out, _ = _run_ps("netsh wlan show interfaces")
    ssid = ""
    for line in net_out.splitlines():
        if "SSID" in line and "BSSID" not in line and ":" in line:
            ssid = line.split(":", 1)[1].strip()
            break

    return ToolResult(
        ok=(code == 0),
        summary=f"Wi-Fi radio is {state}" + (f" (SSID: {ssid})" if ssid else ""),
        data={"state": state, "ssid": ssid, "raw": out},
        error=err if code != 0 else None,
    )


# ---------------------------------------------------------------------------
# 3. Audio Volume Control
# ---------------------------------------------------------------------------
class VolumeArgs(BaseModel):
    level: Optional[int] = Field(
        default=None, ge=0, le=100, description="Target system volume percentage (0-100)."
    )
    mute: Optional[bool] = Field(
        default=None, description="Set True to mute, False to unmute."
    )


@REGISTRY.register(
    name="control_volume",
    description="Get or set Windows system audio volume (0-100) and mute state.",
    category="system",
    args_schema=VolumeArgs,
)
def control_volume(args: VolumeArgs) -> ToolResult:
    from ctypes import POINTER, cast
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

    devices = AudioUtilities.GetSpeakers()
    interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    volume = cast(interface, POINTER(IAudioEndpointVolume))

    if args.level is not None:
        volume.SetMasterVolumeLevelScalar(args.level / 100.0, None)
    if args.mute is not None:
        volume.SetMute(1 if args.mute else 0, None)

    current_pct = round(volume.GetMasterVolumeLevelScalar() * 100)
    is_muted = bool(volume.GetMute())
    return ToolResult(
        ok=True,
        summary=f"System volume is {current_pct}% (muted={is_muted}).",
        data={"volume_percent": current_pct, "muted": is_muted},
    )


# ---------------------------------------------------------------------------
# 4. Screen Brightness Control
# ---------------------------------------------------------------------------
class BrightnessArgs(BaseModel):
    level: Optional[int] = Field(
        default=None, ge=0, le=100, description="Target screen brightness (0-100), or omit to read."
    )


@REGISTRY.register(
    name="control_brightness",
    description="Get or set laptop screen brightness (0-100).",
    category="system",
    args_schema=BrightnessArgs,
)
def control_brightness(args: BrightnessArgs) -> ToolResult:
    import screen_brightness_control as sbc

    if args.level is not None:
        sbc.set_brightness(args.level)
    current = sbc.get_brightness()
    return ToolResult(
        ok=True,
        summary=f"Screen brightness is {current}%.",
        data={"brightness": current},
    )


# ---------------------------------------------------------------------------
# 5. Screenshot
# ---------------------------------------------------------------------------
class ScreenshotArgs(BaseModel):
    filename: Optional[str] = Field(
        default=None, description="Optional PNG filename (saved in Desktop/Reports/screenshots)."
    )


@REGISTRY.register(
    name="take_screenshot",
    description="Capture a screenshot of the Windows desktop and return its saved file path.",
    category="system",
    args_schema=ScreenshotArgs,
)
def take_screenshot(args: ScreenshotArgs) -> ToolResult:
    ts = time.strftime("%Y%m%d_%H%M%S")
    fname = args.filename or f"screenshot_{ts}.png"
    if not fname.lower().endswith(".png"):
        fname += ".png"
    out_path = CONFIG.reports_dir / "screenshots" / Path(fname).name
    img = pyautogui.screenshot()
    img.save(out_path)
    return ToolResult(
        ok=True,
        summary=f"Screenshot saved to {out_path}",
        data={"path": str(out_path), "size": img.size},
    )


# ---------------------------------------------------------------------------
# 6. System Telemetry
# ---------------------------------------------------------------------------
class TelemetryArgs(BaseModel):
    pass


@REGISTRY.register(
    name="get_system_telemetry",
    description="Get live CPU usage, RAM usage/free GB, disk free space, and battery status.",
    category="system",
    args_schema=TelemetryArgs,
)
def get_system_telemetry(_: TelemetryArgs) -> ToolResult:
    vm = psutil.virtual_memory()
    disk = psutil.disk_usage("C:\\")
    batt = psutil.sensors_battery()
    cpu_pct = psutil.cpu_percent(interval=0.3)
    data = {
        "cpu_percent": cpu_pct,
        "ram_total_gb": round(vm.total / (1024**3), 2),
        "ram_free_gb": round(vm.available / (1024**3), 2),
        "ram_used_percent": vm.percent,
        "disk_c_free_gb": round(disk.free / (1024**3), 2),
        "battery_percent": batt.percent if batt else None,
        "power_plugged": batt.power_plugged if batt else None,
    }
    return ToolResult(
        ok=True,
        summary=(
            f"CPU: {cpu_pct}% | RAM: {data['ram_free_gb']}/{data['ram_total_gb']} GB free "
            f"({vm.percent}% used) | Disk C: {data['disk_c_free_gb']} GB free"
        ),
        data=data,
    )


# ---------------------------------------------------------------------------
# 7. Application Lifecycle
# ---------------------------------------------------------------------------
APP_MAP = {
    "chrome": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "google chrome": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "edge": r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    "brave": r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
    "explorer": "explorer.exe",
    "file explorer": "explorer.exe",
    "calculator": "calc.exe",
    "notepad": "notepad.exe",
    "vscode": "code",
    "vs code": "code",
    "terminal": "wt.exe",
    "settings": "ms-settings:",
    "spotify": "spotify:",
    "whatsapp": "whatsapp:",
}


class AppLifecycleArgs(BaseModel):
    action: Literal["launch", "close", "focus", "maximize"] = Field(
        description="Action to perform: 'launch', 'focus', 'maximize', or 'close'."
    )
    app_name: str = Field(
        description="Application name (e.g., 'brave', 'chrome', 'vscode', 'explorer', 'calculator', 'settings', 'whatsapp')."
    )
    url: Optional[str] = Field(
        default=None,
        description="Optional URL to open if launching a web browser.",
    )


@REGISTRY.register(
    name="manage_application",
    description="Launch (maximized for browsers), focus, maximize, or close a Windows desktop application by name.",
    category="system",
    args_schema=AppLifecycleArgs,
)
def manage_application(args: AppLifecycleArgs) -> ToolResult:
    key = args.app_name.strip().lower()
    target = APP_MAP.get(key, args.app_name.strip())
    is_browser = key in ("brave", "chrome", "google chrome", "edge")

    if args.action == "launch":
        if target.endswith(":"):
            os.startfile(target)  # type: ignore[attr-defined]
        elif is_browser:
            cmd = [target, "--start-maximized"]
            if args.url:
                cmd.append(args.url)
            subprocess.Popen(cmd)
        else:
            subprocess.Popen(target, shell=True)
        return ToolResult(
            ok=True,
            summary=f"Launched '{args.app_name}'" + (f" at {args.url}" if args.url else "") + ".",
            data={"app": args.app_name, "target": target, "url": args.url},
        )

    if args.action == "close":
        proc_name = Path(target).stem if "\\" in target or target.endswith(".exe") else key
        code, out, err = _run_ps(
            f"Get-Process -Name '*{proc_name}*' -ErrorAction SilentlyContinue | Stop-Process -Force"
        )
        return ToolResult(
            ok=(code == 0),
            summary=f"Closed processes matching '{proc_name}'.",
            error=err if code != 0 else None,
        )

    if args.action in ("focus", "maximize"):
        import win32con
        import win32gui

        matched = []

        def _enum_cb(hwnd, _):
            if win32gui.IsWindowVisible(hwnd):
                title = win32gui.GetWindowText(hwnd)
                if key in title.lower():
                    matched.append((hwnd, title))

        win32gui.EnumWindows(_enum_cb, None)
        if not matched:
            return ToolResult(ok=False, summary=f"No visible window matching '{args.app_name}'.")
        hwnd, title = matched[0]
        sw = win32con.SW_MAXIMIZE if args.action == "maximize" else win32con.SW_RESTORE
        win32gui.ShowWindow(hwnd, sw)
        win32gui.SetForegroundWindow(hwnd)
        return ToolResult(
            ok=True,
            summary=f"{'Maximized' if args.action == 'maximize' else 'Focused'} window: '{title}'.",
            data={"title": title},
        )

    return ToolResult(ok=False, summary=f"Unsupported action: {args.action}")


# ---------------------------------------------------------------------------
# 8. Desktop GUI Keyboard / Hotkey Input
# ---------------------------------------------------------------------------
class GuiInputArgs(BaseModel):
    text: Optional[str] = Field(
        default=None, description="Text to type into the currently focused window."
    )
    press_enter: bool = Field(
        default=False, description="Press Enter after typing text."
    )
    hotkey: Optional[list[str]] = Field(
        default=None, description="Optional hotkey combo first, e.g. ['ctrl', 'l'] or ['alt', 'tab']."
    )


@REGISTRY.register(
    name="gui_type_and_keys",
    description="Send a hotkey (like ['ctrl', 'l']) and/or type text and press Enter in the currently focused desktop window.",
    category="system",
    args_schema=GuiInputArgs,
)
def gui_type_and_keys(args: GuiInputArgs) -> ToolResult:
    pyautogui.FAILSAFE = False
    if args.hotkey:
        pyautogui.hotkey(*args.hotkey)
        time.sleep(0.3)
    if args.text:
        pyautogui.write(args.text, interval=0.02)
        time.sleep(0.2)
    if args.press_enter:
        pyautogui.press("enter")
    return ToolResult(
        ok=True,
        summary=f"Sent GUI input (hotkey={args.hotkey}, text={bool(args.text)}, enter={args.press_enter}).",
    )
