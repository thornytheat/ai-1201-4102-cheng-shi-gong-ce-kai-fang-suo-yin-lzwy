# 公厕换牌（改名）批次与名称裁定

值班员通过发布入口在一张更正单里提交一批换牌（改名）。系统把每个改名落成**带时间窗的名称占用（name claim）**，并对批次内的名称冲突作出裁定。普通有效窗口沿用目录的左闭右开约定 `[effective_at, expires_at)`。

## 提交格式

在 `/api/releases` 的更正单里增加可选顶层字段 `renames`（与 `upsert`/`remove`/`ban`/`settings` 同级）。每个条目：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `id` | 是 | 被换牌公厕的稳定标识，须是当前有效通告。 |
| `new_name` | 是 | 新名称，非空、长度不超过 200。匹配前做 NFKC + 小写化 + 折叠空白。 |
| `effective_at` | 是 | Unix 秒，新名称生效时刻。 |
| `transition_seconds` | 否 | 换牌过渡期长度，默认 7 天，范围 1 秒至 180 天。旧名称在 `[effective_at, effective_at + transition_seconds)` 内仍可检索。 |

同一 `id` 在一张更正单里只能出现一次（含 `upsert`/`remove`/`ban` 与 `renames` 之间，违反返回 `overlapping-publication`）。同一批次内两个改名不得声明相同的新名称（`duplicate-new-name`）。

## 回执

发布回执在原有计数字段外增加：

- `renamed`：本版真正换牌的行数；`rename_held`：被系统挂起的行数。
- `renames.applied[]`：每行含 `id`、`old_name`、`new_name`、`effective_at`、`expires_at`、`status="applied"`。
- `renames.held[]`：每行含 `id`、`new_name`、`status="held-name-protected"`、`reason` 与 `blocked_by`。挂起行不改写任何记录，原通告继续生效，需在阻断占用到期后重新提交。

## 检索语义

- **按生效新名检索**：换牌生效后，新名只指向换牌后的公厕。
- **过渡期内完整旧名**：只查到原公厕；同一名称在任一时刻最多解析到一个公厕。
- **生效前**：新名查不到，旧名仍指向原公厕。
- **过渡期到期后**：旧名不再解析；新名继续指向换牌后的公厕。
- 只有**完整名称**（归一化后命中某个名称占用）才走权威名称过滤；普通关键词（如 `loo`）仍走原倒排相关性，不受影响。

## 失败、回滚与重试

- 改名引用了不存在的标识等硬错误会让整笔发布原子回滚，**保留上一版通告**，发布版本号不前进。
- 重试同一张改名单（相同 `operation_id` 与相同正文）直接返回原回执，**不新增发布版本**；相同 `operation_id` 携带不同正文返回 `operation-id-in-use`。
- 名称占用与倒排一样按发布版本复制，回滚会把索引、记录与名称占用一起恢复到目标版本（见 TRAP-54）。

## 系统对生效范围的裁定（码头 / 果园街 / 灯塔）

场景：码头公厕周五要换牌，但其新名正是果园街公厕仍在过渡期内、尚未到期的旧名；同批还有灯塔公厕的换牌，三者原定同一天做街牌验收。

系统在**同一个新版本**内逐行裁定，而不是整批拒绝或拆成多次发布：

1. 若新名与另一公厕**当前在用名称**的占用区间重叠，挂起该行，原因为 `new-name-matches-live-title`。
2. 若新名与另一公厕**受保护旧名**的过渡窗口重叠，挂起该行，原因为 `new-name-matches-protected-old-name`，并在 `blocked_by` 记录占用该名的公厕。
3. 不冲突的改名（灯塔）在原定日期正常生效。

这样：灯塔不被果园街旧名到期时间耽搁；一次发布即一个生效范围，原定同一天的街牌验收无需拆成几次；被挂起的码头保留上一版通告，等果园街旧名窗口到期后凭新改名单重新提交即可生效。

## 演练样例

```sh
# 0) 载入初始目录（全局参数 --db 需放在子命令之前；seed 用 --sample 给出样例）
PYTHONPATH=src python3 -m civic_facilities --db var/catalog.sqlite seed --sample sample_data/field_catalog.json
# 1) 果园街先换牌，旧名「果园街服务站」进入 1800 秒过渡期
PYTHONPATH=src python3 -m civic_facilities --db var/catalog.sqlite publish sample_data/signboard_orchard_rename.json
# 2) 周五批次：码头申请占用受保护旧名被挂起，灯塔正常换牌
PYTHONPATH=src python3 -m civic_facilities --db var/catalog.sqlite publish sample_data/signboard_renames.json
```

实现位于 `src/civic_facilities/signboard_renames/`，回归见 `tests/test_signboard_renames.py`。
