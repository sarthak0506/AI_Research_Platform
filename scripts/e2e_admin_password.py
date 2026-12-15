"""Write a random password for the end-to-end stack's admin to the given file (mode 600).

Used by `make e2e-up`; the file lives in the git-ignored frontend/e2e/.state folder and the
password is never printed.
"""

import os
import secrets
import sys


def main(path: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(secrets.token_hex(24) + "\n")


if __name__ == "__main__":
    main(sys.argv[1])
