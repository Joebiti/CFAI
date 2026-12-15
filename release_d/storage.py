"""Application-only atomic hash-checked storage.
Windows uses an OS named mutex per canonical destination across readers and
writers, including worker processes. POSIX atomic replacement remains safe
across processes; striped local reentrant locks also serialize local threads.
The frozen C.3 research writers are unchanged.
"""
import os, time, tempfile, json, errno, hashlib, threading
from contextlib import contextmanager
from pathlib import Path
from app_support import _canonical, _hash
from cfai.projection import _unique, _constant

RETRY_SECONDS = 5.0
WINDOWS = os.name == 'nt'
MUTEX_TIMEOUT_MS = 30000
_LOCKS = tuple(threading.RLock() for _ in range(64))

if WINDOWS:
    import ctypes
    from ctypes import wintypes
    _kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    _kernel.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel.CreateMutexW.restype = wintypes.HANDLE
    _kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _kernel.WaitForSingleObject.restype = wintypes.DWORD
    _kernel.ReleaseMutex.argtypes = [wintypes.HANDLE]
    _kernel.ReleaseMutex.restype = wintypes.BOOL
    _kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel.CloseHandle.restype = wintypes.BOOL

@contextmanager
def destination_lock(path):
    key = hashlib.sha256(os.path.normcase(str(Path(path).resolve())).encode('utf-8')).hexdigest()
    if not WINDOWS:
        with _LOCKS[int(key[:8], 16) % len(_LOCKS)]:
            yield
        return
    # Native mutex avoids lock-file races, survives abrupt worker cancellation,
    # and serializes all cooperating application reads/replacements/deletions.
    handle = _kernel.CreateMutexW(None, False, 'Local\\CFAI2_storage_' + key)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    acquired = False
    try:
        result = _kernel.WaitForSingleObject(handle, MUTEX_TIMEOUT_MS)
        if result == 0x102:
            raise TimeoutError('Timed out waiting for application storage: ' + str(path))
        if result not in (0, 0x80):  # WAIT_OBJECT_0 or WAIT_ABANDONED
            raise ctypes.WinError(ctypes.get_last_error())
        acquired = True
        yield
    finally:
        try:
            if acquired and not _kernel.ReleaseMutex(handle):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            _kernel.CloseHandle(handle)

def sharing_error(exc):
    # CRT open() may report only errno 13, without a WinError attribute.
    # Retry boundedly for application storage; unrelated errors still propagate.
    if not isinstance(exc, PermissionError):
        return False
    code = getattr(exc, 'winerror', None)
    return code in (5, 32, 33) or (WINDOWS and code is None and exc.errno == errno.EACCES)

def retry(operation, *, timeout=RETRY_SECONDS):
    deadline=time.monotonic()+timeout
    delay=.01
    while True:
        try:return operation()
        except PermissionError as e:
            remaining=deadline-time.monotonic()
            if not sharing_error(e) or remaining<=0:raise
            time.sleep(min(delay,remaining));delay=min(.25,delay*2)

def pack(path,payload):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(prefix='.'+path.name+'.',suffix='.tmp',dir=path.parent)
    tmp=Path(name)
    try:
        with os.fdopen(fd,'w',encoding='utf-8',newline='\n') as f:
            f.write(_canonical(dict(payload=payload,digest=_hash(payload)))+'\n')
            f.flush()
            os.fsync(f.fileno())
        with destination_lock(path):
            retry(lambda:os.replace(tmp,path))
    finally:
        if tmp.exists():retry(lambda:tmp.unlink(missing_ok=True))

def unpack(path):
    path=Path(path)
    with destination_lock(path):
        raw=retry(lambda:path.read_text(encoding='utf-8'))
    data=json.loads(raw,object_pairs_hook=_unique,parse_constant=_constant)
    if not isinstance(data,dict) or set(data)!={'payload','digest'} or data['digest']!=_hash(data['payload']):raise ValueError('stored payload hash mismatch: '+str(path))
    return data['payload']

def remove(path):
    with destination_lock(path):
        retry(lambda:Path(path).unlink(missing_ok=True))
