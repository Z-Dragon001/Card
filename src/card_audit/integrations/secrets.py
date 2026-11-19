"""Encrypt saved credentials; Windows binds them to the service user with DPAPI."""
import base64
import os
from pathlib import Path


def _dpapi(data: bytes, decrypt: bool = False) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]

    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    target = Blob()
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    function = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    function.argtypes = [ctypes.POINTER(Blob),ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,
                         ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(Blob)]
    function.restype = wintypes.BOOL
    kernel = ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.LocalFree.argtypes=[ctypes.c_void_p]
    kernel.LocalFree.restype=ctypes.c_void_p
    if not function(ctypes.byref(source),None,None,None,None,1,ctypes.byref(target)):
        raise ValueError('凭据无法加密或解密，请使用原服务账号或重新配置凭据')
    try:
        return ctypes.string_at(target.data,target.size)
    finally:
        kernel.LocalFree(target.data)


class SecretVault:
    def __init__(self, directory: Path):
        self.directory = Path(directory)

    def _fernet(self):
        from cryptography.fernet import Fernet
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = self.directory/'master.key'
        if not path.exists():
            try:
                fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
            except FileExistsError:
                pass
            else:
                with os.fdopen(fd,'wb') as stream:
                    stream.write(Fernet.generate_key())
        return Fernet(path.read_bytes())

    def seal(self,value: str) -> str:
        if not value:return ''
        if os.name=='nt':return 'dpapi:'+base64.b64encode(_dpapi(value.encode())).decode()
        return 'fernet:'+self._fernet().encrypt(value.encode()).decode()

    def open(self,value: str) -> str:
        if not value:return ''
        try:
            kind,token=value.split(':',1)
            if kind=='dpapi' and os.name=='nt':return _dpapi(base64.b64decode(token),True).decode()
            if kind=='fernet':return self._fernet().decrypt(token.encode()).decode()
        except Exception:
            raise ValueError('保存的凭据无法解密，请使用原服务账号或重新配置') from None
        raise ValueError('凭据存储格式与当前系统不兼容')
