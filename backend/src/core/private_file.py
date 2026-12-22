import os


def private_file(path):
    """Create exclusively with access restricted to the current user from the first byte."""
    if os.name != 'nt':
        return os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    import msvcrt
    import pywintypes
    import win32api
    import win32file
    import win32security as security
    token = security.OpenProcessToken(win32api.GetCurrentProcess(), 8)
    try:
        owner = security.GetTokenInformation(token, security.TokenUser)[0]
    finally:
        token.Close()
    sid = security.ConvertSidToStringSid(owner)
    attrs = pywintypes.SECURITY_ATTRIBUTES()
    attrs.SECURITY_DESCRIPTOR = security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        f'D:P(A;;FA;;;{sid})', security.SDDL_REVISION_1)
    try:
        handle = win32file.CreateFile(str(path), win32file.GENERIC_WRITE, 0,
                                      attrs, win32file.CREATE_NEW, 0, None)
    except pywintypes.error as exc:
        if exc.winerror == 80:
            raise FileExistsError(path) from exc
        raise
    fd = msvcrt.open_osfhandle(int(handle), os.O_WRONLY | os.O_BINARY)
    handle.Detach()
    return fd
