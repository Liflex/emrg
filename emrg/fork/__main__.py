from pathlib import Path
import sys
from .instance import serve_controller

if __name__ == "__main__":
    sys.exit(serve_controller(Path(sys.argv[1]), int(sys.argv[2])))
