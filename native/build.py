"""Build once on Windows; the web application only needs bin/rdl_router.exe."""
from pathlib import Path
import shutil
import subprocess
import extract

root = Path(__file__).resolve().parent
extract.generate()
(root/'bin').mkdir(exist_ok=True)
compiler = shutil.which('g++') or r'C:\msys64\ucrt64\bin\g++.exe'
subprocess.run([compiler, '-std=c++20', '-O2', '-DNDEBUG', '-static',
                '-static-libgcc', '-static-libstdc++', '-I'+str(root/'ucrt64/include'),
                str(root/'main.cpp'), '-o', str(root/'bin/rdl_router.exe')], check=True)
