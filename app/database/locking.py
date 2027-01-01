"""Mac/Linux/Windows 로컬 파일 잠금. 네트워크 공유 파일시스템은 지원 범위 밖."""
from contextlib import contextmanager
import os


@contextmanager
def locked_file(path):
    with open(path,"a+b") as stream:
        if os.name=="nt":
            import msvcrt
            if os.fstat(stream.fileno()).st_size==0:
                stream.write(b"\0");stream.flush()
            stream.seek(0)
            msvcrt.locking(stream.fileno(),msvcrt.LK_LOCK,1)
            try: yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
        else:
            import fcntl
            fcntl.flock(stream,fcntl.LOCK_EX)
            try: yield
            finally: fcntl.flock(stream,fcntl.LOCK_UN)
