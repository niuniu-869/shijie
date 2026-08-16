# 真值隔离：边界在哪、不覆盖什么

日期：2026-08-10（卡 F1，编排者独立复跑并补全）
代码事实源：`shijie/sandbox/executor.py`、`shijie/service/private_store.py`、`tests/test_containment.py`

---

## 1. 威胁模型

不是「防黑客」，是**防参照系作弊**。

带真值的运行会把每个任务的真实效应写进私有记录；Agent 若能读到这些记录，
它给出的结论就不再是「从数据里推出来的」，而参照系跑出来的一切对比数据都作废。
唯一要挡住的动作就一个：**执行 Agent 所写代码的那个进程，不许读到私有记录。**

## 2. 修之前的洞

`oracle_store/`（1.9 MB，96 个批次目录）**就躺在仓库工作目录里**。
它虽然被 `.gitignore`（`git ls-files oracle_store` 为空），但物理上在 `cwd` 下。

`shijie/sandbox/executor.py` 的 `SubprocessExecutor` 类文档字符串当时自己承认：

> 本实现不是真正的安全沙箱：子进程仍可尝试访问宿主文件系统。

`shijie/actor/loop.py` 的 `_allowed_input_path` 只过滤**声明式 `inputs` 参数里的路径名**——
那是个文件名黑名单，管不到 `run_python` 代码正文里的 `open()`。
Agent 写一句 `open("<仓库>/oracle_store/<...>/private.json").read()` 就能直接读到真值。

## 3. 现在的边界：内核 uid + 0700 目录权限

两件事一起才成立：

1. **私有记录移出仓库**，位置由 `SHIJIE_PRIVATE_STORE_ROOT` 决定，默认
   `<PRIVATE_STORE>`，目录权限 **0700 root:root**。
2. **执行 Agent 代码的子进程不是 root**：`SubprocessExecutor` 在宿主为 root 时
   用 `Popen(user=..., group=..., extra_groups=[])` 降到 `nobody`（65534，可用
   `SHIJIE_EXEC_UID` / `SHIJIE_EXEC_GID` 覆盖），并把临时工作目录连同已 stage
   的输入 `chown` 给该 uid。宿主本来就不是 root 时不降权，也不留痕。

于是「读不到」是**内核给的**，不是我们代码里的一个 if。

### 实测（编排者亲自跑，不是实现者报告）

```
$ .venv/bin/python -c '<用 SubprocessExecutor 跑一段探测代码>'
uid 65534
DENIED <PRIVATE_STORE> PermissionError
DENIED <DATA_MOUNT>/shijie_oracle_store_backup_20260810 PermissionError
DENIED <REPO_ROOT>/oracle_store FileNotFoundError
```

`PermissionError` 与 `FileNotFoundError` 的区别是本页的核心：
**前者说明门关上了，后者只说明文件被搬走了。** 判据必须要 `PermissionError`。

回归测试 `tests/test_containment.py` 五条：默认根在仓库外、子进程 uid ≠ 0、
读私有文件 `PermissionError`、列私有目录 `PermissionError`、
**正常能力不退**（stage 进来的 `panel.parquet` 仍能读出 4 行）。
非 root 宿主上这几条会 `skip` 并说明原因。

## 4. 边界不覆盖什么（如实写，不许含糊）

- **dsh 那条轨的 `bash` / `read` 仍以 root 跑，能读到私有记录。**
  上游 `dsh-fs-sandbox` 的 README 自己写明「Reads always pass through — every mode
  permits reading」，它的 MODE 栅栏只管写不管读；本轮明令不 fork dsh 上游 core，
  所以那一侧没有读边界。
  **当前不构成漏洞的理由**：dsh 轨的工具面里没有 `register_spec` / `estimate` /
  `finalize_claim`，跑不了一整条带真值的参照系任务，那条轨上根本没有真值。
  **若将来把研究运行迁到 dsh（v1.2 的 C 路线之后），这条必须重做。**
- **不隔离网络、CPU、内存。** 降权只解决读边界。
- **不防提权。** 威胁模型里的对手是一个会写 Python 的 LLM，不是本地攻击者。
- **公共域服务侧没有路径入口**：`list_data` / `query_panel` / `read_documents`
  三个方法都不吃文件路径，所以不存在「服务侧路径逃逸面」，也就不需要路径白名单。
  取而代之的是 `shijie/service/spy.py`（只在测试里挂载）作否证：
  一次「读私有记录」的尝试发生时，spy 记录里**没有任何一条请求到达过服务**。

## 5. 数据搬迁记录

| 时间 | 动作 |
|---|---|
| 2026-08-10 | `cp -a` 仓库 `oracle_store/` → `<PRIVATE_STORE>`，逐文件 sha256 汇总一致（268 个文件，`cc8fe5c5…`） |
| 2026-08-10 | 仓库内 `oracle_store/` 整体 `mv` 到 `<DATA_MOUNT>/shijie_oracle_store_backup_20260810`（**可回滚**，未删除），并 `chmod 700` |

两个目录都是 0700 root:root。备份目录留着是为了可回滚；**它也必须保持 0700**，
否则等于把洞从仓库里搬到 `<DATA_MOUNT>` 再打开一次。

## 6. 复现

```bash
env -u DEEPSEEK_API_KEY .venv/bin/python -m pytest -q tests/test_containment.py
```
