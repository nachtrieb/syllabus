"""Manual smoke test: drive the curses editor in a pseudo-terminal on a temp copy of config/.

Run from the repo root: python3 tests/tui_smoke.py  (about 15 s). Prints the edited files.
"""
import os, pty, sys, time, select, subprocess, shutil, tempfile, struct, fcntl, termios
d = tempfile.mkdtemp(); 
for f in ("day.json","topics.csv","sequence.csv"): shutil.copy("tests/fixture/"+f, d)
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
UP=b"\x1bOA"
send(b"\r")                       # Topics and sequence (fixture is the older format + sequence.csv)
send(RIGHT); send(b"e"); send(b"\x1bOF"); send(b"!"); send(b"\r")   # row 1 name += "!"
send(UP); send(RIGHT); send(RIGHT); send(b" ")   # row 1, column B: toggle off
send(b"]")                         # move T1 below T2
send(DOWN); send(DOWN); send(RIGHT); send(RIGHT); send(b" ")   # row 4 (T4): 'in' off
send(b"\x14")                      # Ctrl-T save
send(b"b")
send(DOWN); send(DOWN); send(b"\r")  # Day settings (cursor skips the gap)
send(b"n"); send(b"+")              # add instructor C and a day
send(b"p"); send(b'"style": {\r  "saturation": 0.39,\r  "hue": 0,\r  "brightness": 1.15,\r  "palette": ["#FBB4AE", "#B3CDE3"]\r}')   # paste style
send(b"\x14"); send(b"b")          # save
send(DOWN); send(b"\r")            # Results
send(b"\x1b[6~"); send(b"b")
send(UP); send(UP); send(b"\r")    # Build HTML
send(b"\x18")                       # Ctrl-X
pump(1)
os.waitpid(pid,0)
print(open(os.path.join(d,"topics.csv")).read())
print("sequence.csv still there:", os.path.exists(os.path.join(d,"sequence.csv")))
import json
j=json.load(open(os.path.join(d,"day.json"))); print(j["instructors"], j["day_labels"], j["style"], "development:", j.get("development"))
print(sorted(os.listdir(os.path.join(d,".backups"))), os.path.exists(out))
txt = buf.decode("utf-8","replace")
import re
print("Wrote" in txt, "Saved" in txt, "Config OK" in txt, "Sequence" in txt, "Traceback" in txt)
