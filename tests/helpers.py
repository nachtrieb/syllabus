import json
import os
import shutil
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Tests use their own fixture so that R. can change config/ freely.
SAMPLE = os.path.join(HERE, "tests", "fixture")


def make_config(topics=None, sequence=None, day_overrides=None, timetable=None):
    """Copy the sample config to a temp dir, apply overrides, return the dir."""
    d = tempfile.mkdtemp(prefix="syllabus-test-")
    for f in ("day.json", "topics.csv", "sequence.csv"):
        shutil.copy(os.path.join(SAMPLE, f), d)
    if day_overrides:
        with open(os.path.join(d, "day.json")) as f:
            day = json.load(f)
        for k, v in day_overrides.items():
            if isinstance(v, dict) and isinstance(day.get(k), dict):
                day[k].update(v)
            else:
                day[k] = v
        with open(os.path.join(d, "day.json"), "w") as f:
            json.dump(day, f)
    if topics is not None:
        with open(os.path.join(d, "topics.csv"), "w") as f:
            f.write("id,name,hours,instructors\n")
            for t in topics:
                f.write(",".join(str(x) for x in t) + "\n")
        if sequence is None:
            sequence = [t[0] for t in topics]
    if sequence is not None:
        with open(os.path.join(d, "sequence.csv"), "w") as f:
            f.write("topic_id\n" + "".join(s + "\n" for s in sequence))
    if timetable is not None:
        with open(os.path.join(d, "timetable.csv"), "w") as f:
            f.write("day,start,end,what\n" + "".join(",".join(r) + "\n" for r in timetable))
    return d
