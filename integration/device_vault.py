# ==============================================================================
# File: integration/device_vault.py
# Role in project: Windows DPAPI credential protection helper (`seal` / `unseal`).
# Responsibilities:
#   1. Encrypt (`CryptProtectData`) and decrypt (`CryptUnprotectData`) raw bytes
#      bound to the currently logged-in Windows user via `crypt32.dll`.
#   2. Allocate/read Win32 `DATA_BLOB` structures cleanly via `ctypes` and always
#      free DPAPI-allocated output buffers using `kernel32.LocalFree`.
#   3. Expose `seal(value)` and `unseal(value)` string wrappers that Base64-encode
#      and decode protected tokens for safe JSON storage in `device.json`.
# ==============================================================================
"""Current Windows user DPAPI envelope; no additional password or external service."""
# Import `sys` and `base64` for platform/encoding support when wrapping DPAPI byte blobs as JSON strings.
import sys,base64

# Encrypt (`protect=True`) or decrypt (`protect=False`) raw `data` bytes using the current Windows user's DPAPI key.
def transform(data,protect):
    # Import `ctypes` lazily inside the Windows-only call so non-Windows imports never fail.
    import ctypes as c
    # Import `wintypes` for exact Win32 `DWORD` and `BOOL` C type definitions.
    from ctypes import wintypes as w
    # Define the Win32 `CRYPTOAPI_BLOB` (`DATA_BLOB`) structure holding byte length (`cbData`) and pointer (`pbData`).
    class Blob(c.Structure):
        # Match Windows SDK field layout: 32-bit unsigned size followed by pointer to unsigned byte buffer.
        _fields_=[('cbData',w.DWORD),('pbData',c.POINTER(c.c_ubyte))]
    # Copy input bytes into a ctypes ubyte array, wrap it in `src` Blob, and prepare empty `dst` output Blob.
    buf=(c.c_ubyte*len(data)).from_buffer_copy(data);src=Blob(len(data),buf);dst=Blob()
    # Load Windows `crypt32.dll` (DPAPI functions) and `kernel32.dll` (`LocalFree`) with `use_last_error=True`.
    crypt=c.WinDLL('crypt32',use_last_error=True);kernel=c.WinDLL('kernel32',use_last_error=True)
    # Declare `LocalFree` signature so DPAPI-allocated heap memory is freed safely without pointer truncation on 64-bit Windows.
    kernel.LocalFree.argtypes=[c.c_void_p];kernel.LocalFree.restype=c.c_void_p
    # Select `CryptProtectData` when sealing or `CryptUnprotectData` when unsealing.
    fn=crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    # Declare the 7-parameter Win32 DPAPI function prototype and `BOOL` return type.
    fn.argtypes=[c.POINTER(Blob),c.c_void_p,c.c_void_p,c.c_void_p,c.c_void_p,w.DWORD,c.POINTER(Blob)];fn.restype=w.BOOL
    # Invoke DPAPI with `CRYPTPROTECT_UI_FORBIDDEN` (`1`) so Windows never blocks a background process with a UI prompt.
    if not fn(c.byref(src),None,None,None,None,1,c.byref(dst)):raise OSError('Windows credential protection failed')
    # Copy the output bytes into Python-managed memory and guarantee `LocalFree` runs on `dst.pbData`.
    try:return c.string_at(dst.pbData,dst.cbData)
    # Release the Win32 heap buffer allocated by `CryptProtectData`/`CryptUnprotectData`.
    finally:kernel.LocalFree(c.cast(dst.pbData,c.c_void_p))

# Encrypt a UTF-8 string with Windows DPAPI and return a Base64 ASCII string suitable for JSON storage.
def seal(value):return base64.b64encode(transform(value.encode(),True)).decode()
# Strictly decode a Base64 string, decrypt it with Windows DPAPI, and return the original UTF-8 token string.
def unseal(value):return transform(base64.b64decode(value,validate=True),False).decode()
