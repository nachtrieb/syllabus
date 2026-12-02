"""Manual smoke test: drive the curses editor in a pseudo-terminal on a temp copy of config/.

Run from the repo root: python3 tests/tui_smoke.py  (about 15 s). Prints the edited files.
"""
import os, pty, sys, time, select, subprocess, shutil, tempfile, struct, fcntl, termios
d = tempfile.mkdtemp(); 
for f in ("day.json","topics.csv","sequence.csv"): shutil.copy("config/"+f, d)
out = os.path.join(d, "s.html")
pid, fd = pty.fork()
if pid == 0:
    os.environ["TERM"]="xterm-256color"
    os.execvp("python3", ["python3","-m","syllabus","edit","--config",d,"--out",out])
fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 120, 0, 0))
buf=b""
def pump(t=0.6):
    global buf
    end=time.time()+t
    while time.time()<end:
        r,_,_=select.select([fd],[],[],0.05)
        if r:
            try: buf+=os.read(fd,65536)
            except OSError: return
def send(s): os.write(fd, s); pump(0.8)
pump(3)
DOWN=b"\x1bOB"; RIGHT=b"\x1bOC"
send(DOWN); send(b"\r")            # Topics
send(RIGHT); send(b"e"); send(b"\x1bOF"); send(b"!"); send(b"\r")   # edit name of row 1 (End, append "!")
send(b"\x14")                      # Ctrl-T save
send(b"b")
send(DOWN); send(b"\r")            # Sequence
send(b"]"); send(b"\x14"); send(b"b")   # move T1 down, save
send(DOWN); send(DOWN); send(b"\r")   # Build HTML (cursor at sequence idx2 -> +2 = build)
send(b"\x18")                       # Ctrl-X
pump(1)
os.waitpid(pid,0)
print(open(os.path.join(d,"topics.csv")).read())
print(open(os.path.join(d,"sequence.csv")).read().split())
print(os.listdir(os.path.join(d,".backups")), os.path.exists(out))
txt = buf.decode("utf-8","replace")
import re
print("Wrote" in txt, "Saved" in txt, "Config OK" in txt)
