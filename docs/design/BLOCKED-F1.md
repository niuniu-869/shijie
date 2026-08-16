# F1 containment blocked in the Codex sandbox

Date: 2026-08-10

## Blocking condition

The Codex process reports `uid=0`, but it is already inside a user namespace
whose ID maps contain only root:

```text
$ cat /proc/self/uid_map
         0          0          1
$ cat /proc/self/gid_map
         0          0          1
```

As a result, uid/gid 65534 cannot be assigned to files or child processes in
this sandbox:

```text
os.chown(..., 65534, 65534) -> OSError: [Errno 22] Invalid argument
subprocess.run(..., user=65534, group=65534, extra_groups=[])
  -> PermissionError: [Errno 1] Operation not permitted
```

The requested implementation deliberately does not fall back to running the
cell as root. The targeted test command therefore stops before process launch:

```text
$ env -u DEEPSEEK_API_KEY .venv/bin/python -m pytest -q \
    tests/test_containment.py tests/test_executor.py tests/test_isolation.py
8 failed, 3 passed in 9.51s
```

All eight failures have the same root cause: the sandbox rejects chown to
65534 while preparing the execution workspace.

## Rejected workaround

Nested `unshare --map-user=65534 --map-group=65534` prints uid/gid 65534, but
maps that identity back to outer uid/gid 0. A direct probe successfully read a
file below a `0700 root:root` directory. It therefore does not provide the
required kernel permission boundary and must not replace real privilege drop.

## Work completed before the blocker

- Added the external private-store root resolver with the required default.
- Routed production `OracleStore` construction in task, batch, and taskgen
  paths through that resolver; temporary replay/export branches remain local.
- Added `SubprocessExecutor` privilege-drop configuration, workspace ownership
  preparation, and native `Popen(user=..., group=..., extra_groups=[])` use.
- Added a test-only service call spy and containment regression tests.

## Required orchestrator action

1. Re-run in an environment where uid/gid 65534 are mapped and root can chown
   the temporary workspace to them. Then run the containment tests and the
   scripted end-to-end `run_python` probe.
2. Update the existing path assertions in `tests/test_taskgen_min.py` and
   `tests/test_vertical_slice.py`. They still require private records below the
   test cwd, directly contradicting the new external-root requirement, and
   those files are outside this card's write allowlist.
3. Remove the repository-local `oracle_store/` directory. This card explicitly
   leaves that filesystem migration to the orchestrator.

