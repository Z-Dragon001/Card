"""Verify process birth identity before inspecting or ending our own helpers."""
import os
import subprocess


def process_birth(pid):
    if not pid:return None
    if os.name=='nt':
        import ctypes
        from ctypes import wintypes
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
        kernel.OpenProcess.restype=wintypes.HANDLE
        kernel.GetProcessTimes.argtypes=[wintypes.HANDLE,*([ctypes.POINTER(wintypes.FILETIME)]*4)]
        kernel.GetExitCodeProcess.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD)]
        kernel.CloseHandle.argtypes=[wintypes.HANDLE]
        handle=kernel.OpenProcess(0x1000,False,int(pid))
        if not handle:return None
        try:
            code=wintypes.DWORD()
            if not kernel.GetExitCodeProcess(handle,ctypes.byref(code)) or code.value!=259:return None
            values=[wintypes.FILETIME() for _ in range(4)]
            if not kernel.GetProcessTimes(handle,*[ctypes.byref(v) for v in values]):return None
            return str((values[0].dwHighDateTime<<32)|values[0].dwLowDateTime)
        finally:kernel.CloseHandle(handle)
    try:
        # Linux /proc start ticks distinguish reused process IDs.
        from pathlib import Path
        value=Path(f'/proc/{int(pid)}/stat').read_text()
        return value[value.rindex(')')+2:].split()[19]
    except (OSError,ValueError,IndexError):return None


def terminate_identity(pid,birth,tree=False):
    if not birth or process_birth(pid)!=birth:return
    if os.name=='nt':
        subprocess.run(['taskkill','/PID',str(pid),*(['/T'] if tree else []),'/F'],
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW,timeout=8)
    else:
        import signal
        os.kill(pid,signal.SIGTERM)
