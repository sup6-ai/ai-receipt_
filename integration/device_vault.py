"""Current Windows user DPAPI envelope; no additional password or external service."""
import sys,base64

def transform(data,protect):
    import ctypes as c
    from ctypes import wintypes as w
    class Blob(c.Structure):
        _fields_=[('cbData',w.DWORD),('pbData',c.POINTER(c.c_ubyte))]
    buf=(c.c_ubyte*len(data)).from_buffer_copy(data);src=Blob(len(data),buf);dst=Blob()
    crypt=c.WinDLL('crypt32',use_last_error=True);kernel=c.WinDLL('kernel32',use_last_error=True)
    kernel.LocalFree.argtypes=[c.c_void_p];kernel.LocalFree.restype=c.c_void_p
    fn=crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    fn.argtypes=[c.POINTER(Blob),c.c_void_p,c.c_void_p,c.c_void_p,c.c_void_p,w.DWORD,c.POINTER(Blob)];fn.restype=w.BOOL
    if not fn(c.byref(src),None,None,None,None,1,c.byref(dst)):raise OSError('Windows credential protection failed')
    try:return c.string_at(dst.pbData,dst.cbData)
    finally:kernel.LocalFree(c.cast(dst.pbData,c.c_void_p))

def seal(value):return base64.b64encode(transform(value.encode(),True)).decode()
def unseal(value):return transform(base64.b64decode(value,validate=True),False).decode()
