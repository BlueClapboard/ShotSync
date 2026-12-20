"""The command that installs the CUDA component (cuda.install_command) only uses options that pip knows (a
renaming of the program's words once turned pip's --target into --reference, and the install failed)."""

import re
import subprocess
import sys

from shotsync import cuda


def test_the_install_command_uses_options_pip_knows():
    cmd = cuda.install_command(sys.executable)
    assert cmd[1:4] == ["-m", "pip", "install"] and cmd[-1] == cuda.PACKAGE
    assert cmd[cmd.index("--target") + 1] == str(cuda.ADDON)  # (in the program's folder)
    known = subprocess.run([sys.executable, "-m", "pip", "install", "--help"], capture_output=True, text=True).stdout
    for option in (x for x in cmd if x.startswith("--")):
        assert re.search(rf"(^|[\s,]){re.escape(option)}([\s=<,]|$)", known, re.M), option
