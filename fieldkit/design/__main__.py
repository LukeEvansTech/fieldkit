import sys

from . import build, swift

if sys.argv[1:] == ["swift"]:
    print(swift(), end="")
else:
    build()
