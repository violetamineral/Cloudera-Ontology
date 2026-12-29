"""테스트 전용 가짜 클러스터: `hdfs` 셸 스크립트(로컬 폴더로 매핑)와 가짜 Impala 연결.
SQL 문법이나 권한은 검증하지 못한다. 앱의 순서·건수·정리 로직만 확인한다."""
import os
import re
import stat

import pyarrow.parquet as pq

SCRIPT = r'''#!/bin/bash
# ofs://svc/a/b 는 로컬의 ofs/a/b 폴더로 매핑한다
p() { case "$1" in ofs://svc*) echo "$FAKE_HDFS_ROOT/ofs${1#ofs://svc}";; ofs://*) echo /nonexistent;; *) echo "$FAKE_HDFS_ROOT$1";; esac; }
echo "$*" >> "$FAKE_HDFS_ROOT/../calls.log"
shift; op="$1"; shift
case "$op" in
 -test) [ -e "$(p "$2")" ];;
 -mkdir) mkdir -p "$(p "$2")";;
 -put) f=0; if [ "$1" = "-f" ]; then f=1; shift; fi
   dst="$(p "${@: -1}")"
   for s in "${@:1:$#-1}"; do
     d="$dst"; [ -d "$dst" ] && d="${dst%/}/$(basename "$s")"
     if [ $f = 0 ] && [ -e "$d" ]; then echo "put: File exists" >&2; exit 1; fi
     cp "$s" "$d" || exit 1
   done;;
 -get) cp "$(p "$1")" "$2";;
 -ls) if [ "$1" = "-d" ]; then echo "drwx------ - appsvc g 0 2026-01-01 00:00 $2"; exit 0; fi
   d="$(p "$1")"; [ -e "$d" ] || { echo "ls: No such file or directory" >&2; exit 1; }
   echo "Found"; for f in "$d"/*; do [ -e "$f" ] || continue; t=-; [ -d "$f" ] && t=d
   echo "${t}rw-r--r-- 3 u g $(stat -c %s "$f") 2026-01-01 00:00 $1/$(basename "$f")"; done; true;;
 -mv) mv -n "$(p "$1")" "$(p "$2")";;
 -chmod) chmod "$1" "$(p "$2")";;
 -rm) rm -rf "$(p "${@: -1}")";;
esac'''


def install(root: str) -> None:
    b = os.path.join(root, "bin")
    os.makedirs(b, exist_ok=True)
    os.makedirs(os.path.join(root, "fs"), exist_ok=True)
    p = os.path.join(b, "hdfs")
    with open(p, "w") as f:
        f.write(SCRIPT)
    os.chmod(p, os.stat(p).st_mode | stat.S_IEXEC)
    os.environ["PATH"] = b + os.pathsep + os.environ["PATH"]
    os.environ["FAKE_HDFS_ROOT"] = os.path.join(root, "fs")


class FakeImpala:
    def __init__(self):
        self.tables, self.log, self.fail_on, self.dbs = {}, [], None, ["default", "db"]

    # connection
    def cursor(self):
        return self

    def close(self):
        pass

    # cursor
    def fetchall(self):
        return self.rows

    def execute(self, sql, configuration=None):
        self.log.append(sql)
        self.rows = []
        if self.fail_on and self.fail_on in sql:
            raise RuntimeError(f"AnalysisException: injected failure ({self.fail_on})")
        q = re.findall(r"`([^`]+)`\.`([^`]+)`", sql)
        if sql.startswith("SELECT CAST(x.v"):
            self.rows = [("ok", "STRING")]
        elif sql.startswith("SELECT 1"):
            self.rows = [(1,)]
        elif sql.startswith("SHOW DATABASES"):
            self.rows = [(d, "") for d in self.dbs]
        elif sql.startswith("CREATE DATABASE"):
            self.dbs.append(re.search(r"`(.*?)`", sql).group(1))
        elif sql.startswith("SHOW TABLES"):
            name = re.search(r"LIKE '(.*)'", sql).group(1)
            db = re.search(r"IN `(.*?)`", sql).group(1)
            self.rows = [(name,)] if (db, name) in self.tables else []
        elif sql.startswith("CREATE EXTERNAL"):
            loc = re.search(r"LOCATION '(.*)'", sql).group(1)
            loc = loc.replace("ofs://svc", "/ofs")
            data = pq.read_table(os.environ["FAKE_HDFS_ROOT"] + loc)
            self.tables[q[0]] = {"rows": data.to_pylist(), "cols": [], "ver": None}
        elif sql.startswith("CREATE TABLE"):
            cols = re.findall(r"^  `(\w+)`\s+(\S+)", sql, re.M)
            self.tables[q[0]] = {"rows": [], "cols": cols, "ver": re.search(r"'format-version'='(\d)'", sql).group(1)}
        elif sql.startswith("DESCRIBE FORMATTED"):
            t = self.tables[q[0]]
            self.rows = [("Table Parameters:", None, None), ("", "format-version      ", t["ver"]),
                         ("", "table_type", "ICEBERG")]
        elif sql.startswith("DESCRIBE"):
            self.rows = [(n, t.lower(), "") for n, t in self.tables[q[0]]["cols"]]
        elif sql.startswith("SELECT COUNT"):
            self.rows = [(len(self.tables[q[0]]["rows"]),)]
        elif sql.startswith("INSERT"):
            dst, src = q[0], q[1]
            if "OVERWRITE" in sql:
                self.tables[dst]["rows"] = []
            self.tables[dst]["rows"] = self.tables[dst]["rows"] + self.tables[src]["rows"]
        elif sql.startswith("DROP"):
            self.tables.pop(q[0], None)
        else:
            raise AssertionError(sql)
