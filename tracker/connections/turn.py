# no Django here, many can wait
import fcntl
import os
import sys
import time


def take(paths):
    for path in paths:
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
        else:
            return fd
    return None


def wait(line, places):
    # first come, first served
    queue = os.open(line, os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(queue, fcntl.LOCK_EX)
    while (fd := take([f"{line}-{n}" for n in range(places)])) is None:
        time.sleep(0.5)
    os.close(queue)
    # held until the command ends
    os.set_inheritable(fd, True)


# line, places, more lines, --, command
def main(args):
    at = args.index("--")
    for n in range(0, at, 2):
        wait(args[n], int(args[n + 1]))
    os.execv(args[at + 1], args[at + 1:])


if __name__ == "__main__":
    main(sys.argv[1:])
