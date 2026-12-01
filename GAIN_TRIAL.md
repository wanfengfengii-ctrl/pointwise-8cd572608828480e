# 现场试调办理

调音台的 JSON HTTP 地址、标识规则和普通接口沿用 README。试调的 `request_id` 在厅场内单独识别，可与普通发令号或现场操作号同文。

| 请求 | 参数 |
| --- | --- |
| `POST /gain-trial` 开试 | `hall`、`request_id`、`action` 为 `begin`、`change` 为 README 中的 `transfer` 格式，`steps` 为 1 至 10 的整数 |
| `POST /gain-trial` 保留 | `hall`、`request_id`、`action` 为 `keep` |
| `POST /gain-trial` 撤回 | `hall`、`request_id`、`action` 为 `discard` |
| `GET /gain-trial` | 查询参数 `hall` |

开试须在厅场开放时办理。转拨越界时返回 `422 range_exceeded`，仍可申请合法的首笔试调。未知厅场或本厅尚未开试时，查试调返回 404。已成功开试后，另号开试返回 409。保留与撤回针对本厅这次试调，尚未开试返回 404。已办成功的试调动作原号同参可复领首执，包括关场后。已办号改参或新的处置号与既定处置冲突时返回 409。

## 查试调与正式调节

试调首执返回 `hall`、`request_id`、`action`、`status`、`sequence` 和全厅实际增益 `before`、`after`。开试、保留、撤回的首执状态依次为 `active`、`kept`、`discarded`。`sequence` 可与普通首执的 `sequence` 比较先后。

查询返回 `hall`、当前试调 `status`、全服务采用的 `policy`、当前实值 `levels`、未试调的 `reference_levels` 和按序排列的试调 `receipts`。试调处置后，`reference_levels` 固定为处置前的参考值。`/listen` 继续使用当前实值，`/preview` 继续按实值给出只读投影。

参考值表示同一厅场从开试前起，只办理开试后已经成功的正式操作时会有的增益。现场 `/manual` 仍设定指定声道的绝对值，远端 `/submit` 仍按原 `change` 的绝对设值或相对转拨语义办理。两边合法时以原格式领普通首执，首执的 `before`、`after` 仍是本次实调的实际前后值。`trial_conflict` 与 `range_exceeded` 的正式拒绝沿用 `/submit` 和 `/request` 的 `status: rejected` 与 `reason`，原号以后可复领。

公布并采用一种口径。`keep_trial` 在仅参考值允许正式单时以 `trial_conflict` 拒绝，试调继续待处置。`apply_formal` 在同一情形下撤试并完成正式单，试听与查询只能看见该次办理前的实值或整笔生效后的值。正式首执以前者和后者为实际前后值。该次自动撤试仍出现在 `receipts`，`action` 为 `discard`，使用 `trigger_request_id` 标出正式发令号，沿用该正式首执的 `sequence`，并列出整笔全厅实际前后值。

## 收场复盘

试调为 `active` 时 `/close` 返回 409。已处置的试调厅场可按原入口收场，继续核清普通远端请求。`/report` 的 `operations` 沿原方式保存正式实调。新增 `trial` 保留收场时的试调查询内容及 `formal_operations`。其中每条记录用 `sequence` 指向试调未结时双边办理成功的普通首执，并列出 `reference_before`、`reference_after`，两者的声道范围与该普通首执相同。试调首执与普通首执按共同的厅场序次核对，自动撤试与触发正式单是同一次生效。普通厅场及旧复盘沿用原格式。

## 请求样例

用 README 的开场和单位短样，把厅场号设为 `main`。向 `/gain-trial` 发开试请求。

```json
{"hall":"main","request_id":"trial","action":"begin","change":{"kind":"transfer","source":"L","target":"R","steps":2}}
```

向 `/manual` 发 `{"hall":"main","operation_id":"set-left","channel":"L","gain":5}`，实听混声为 `[11]`。向 `/gain-trial` 发 `{"hall":"main","request_id":"end","action":"discard"}` 后，实听混声为 `[9]`。收场复盘应能查出现场设值的实际前后值 `(4,6)→(5,6)` 及参考前后值 `(6,4)→(5,4)`。

另开一厅，使用同样的初值和试调。试调未结时向 `/submit` 发 `{"hall":"main","request_id":"reference-only","change":{"kind":"transfer","source":"L","target":"R","steps":5}}`。按公布口径，或者留下原号拒绝并继续听到 `(4,6)`，或者原号成功并将试调结为已撤、实值一次到 `(1,9)`。同样开试后申请 R 向 L 转拨 5 时，原号应为 `trial_conflict`，实值仍为 `(4,6)`。

现有 `.pointwise-runtime.json` 继续调用普通班次回归和演示。实现试调后，可以运行 `python3 -B gain_trial_examples.py` 重跑上述公开业务场景。脚本复用原转拨的断答代理和同库重开夹具。若台厅转拨路径有变，演练断点可随之移动，仍在正式首个结局成立后丢弃答复。
