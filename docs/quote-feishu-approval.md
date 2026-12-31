# 报价工作台：飞书审批（#490）

DevMind 保存报价修订、执行现有报价授权规则、填写当前飞书表单并同步实例。飞书负责流程、分支、审批人和审批顺序。只有对应修订被明确免审批、整体批准，或属于迁移前已正式发布的历史数据时，才能按原权限正式使用。关闭飞书集成不会放宽批准条件。

## 正式发布首次自动绑定

正式部署的 runtime 初始化会在现有飞书应用 ID 匹配已审核的发布应用时，从飞书读取真实企业及正式审批定义，按已审核控件 ID、名称和类型校验并首次绑定。应用密钥沿用现有服务器环境变量；归档连接保持原样。无需在报价工作台手工配置。已存在、草稿或已停用的配置不覆盖。权限不足或模板不匹配时停止发布初始化，不会放行报价或发起审批。默认本地环境不开启，可用 `QUOTATION_APPROVAL_BOOTSTRAP_ENABLED=false` 停止首次绑定。事件回调仍需另行配置，未配置时由轮询对账。 正式模板的 Quotation Notes 以及 Software/Others 的 Description 已改为多行文本控件，自动绑定使用 2026-12-31 已复核的新控件 ID；若以后重建控件，需要在首次生产绑定前重新核对配置。

## 其他环境的管理员首次配置

1. 请飞书管理员准备企业自建应用和审批模板。在 Django Admin 的 `StorageConnection` 录入或复用该应用，选择企业应用模式，填写飞书真实企业标识（`tenant_key`）；不用创建供审批代发的个人账号。服务端用企业信息接口验证实际租户。请勿把其他应用的 Open ID、个人 Drive 令牌或归档用的占位租户标识复制进来。
2. 至少开通 `approval:definition`（定义/订阅）、`approval:instance`（实例）、`approval:approval:readonly`（事件）、`tenant:tenant:readonly`（核对企业身份）、`contact:user.id:readonly`（按邮箱查提交人），或飞书文档列出的等效权限。提交人有 allauth 邮箱记录时，账号邮箱须已验证。当账号没有任何 allauth 邮箱记录时，允许使用格式有效、未与其他账号或邮箱记录冲突的账号邮箱。两种情况均要求提交时邮箱与当前账号一致，且飞书能在该应用可见通讯录内用同一邮箱唯一查到 Open ID；飞书接口不支持部分企业邮箱类型。没有匹配时请先修复身份，不会用管理员代替。
3. 在报价工作台打开 **飞书审批设置**（`/quotation/feishu-approval`），选择应用，输入从飞书审批管理后台得到的 `Approval Code`。选 **连接并识别字段**。验收时请使用独立测试应用、测试模板和授权测试审批人。不要拿生产配置联调。
4. 检查推荐和异常项。自定义 ID 精确匹配可默认选中；没有 ID 的旧模板也可以手动选择。不需要发给飞书的可选字段选择「不填充」。选择 **预览填充**，用模拟报价检查币种、折扣和明细，确认后一次性启用。保存草稿不替换正在使用的映射；预览不会提交审批。
5. 订阅从管理后台配置飞书开发者平台事件 **审批定义更新**（`approval.approval.updated_v4`）和 **审批实例状态变更**（`approval_instance`）。选择使用 HTTP 请求地址，应为 `https://<DevMind>/api/v1/quotation/feishu/approval/events/<StorageConnection ID>`。配置 Encrypt Key 和 Verification Token，并将其通过服务端机密配置 `QUOTATION_APPROVAL_WEBHOOKS` 注入，格式为 `{"<App ID>": {"encrypt_key": "…", "verification_token": "…"}}`。在设置页点「订阅审批事件」绑定到指定定义；同一应用/定义不需重复订阅。没有事件时仍会轮询。回调只触发读取，不以事件中的状态放行。

## 字段与控件

| 作用域 | 稳定业务键 | 值及兼容格式 |
| --- | --- | --- |
| 报价标识 | `quote_no`, `revision`, `quote_date`, `validity` | 编号、修订、报价日和到期日；文本、数字、日期控件按类型映射。日期按 `QUOTATION_APPROVAL_TIME_ZONE` 的本地零点传 RFC3339。 |
| 客户、人员和产品 | `customer_name`, `customer_contact`, `customer_email`, `creator`, `submitter`, `product_line`, `currency` | 快照中的客户与创建人，实际提交人的邮箱或应用内联系人 Open ID；币种/产品线可匹配文本或唯一静态选项。 |
| 金额及折扣 | `software_subtotal`, `other_subtotal`, `subtotal`, `max_discount`, `tax_label`, `tax_rate`, `tax_mode`, `tax_amount`, `deduction_amount`, `grand_total` | 复用修订快照，不重算金额。`max_discount` 为最高核定折扣。对每个同币种明细，取录入折扣和按目录价计算的优惠幅度中较高的一项，再取整单最大值。没有有效目录价时使用录入折扣。按原始精度判断是否超限，显示时向上保留最多六位小数。建议将旧模板中的「最大录入折扣」改名为「最高核定折扣」。数值百分比用百分点（`20` 表示 `20%`），文本加单位。减税报价若传税额，必须同时传计税方向。金额控件必须支持该币种，不做换汇。 |
| 明细 | `items` → `product_name`, `description`, `quantity`, `list_price`, `discount_percent`, `net_price`, `line_total`, `item_currency`, `item_type` | `fieldList` 逐行、逐列映射，可保存完整软件及其他费用行。手填行若没有目录名称，产品标识使用该行原始描述；多行值使用多行文本控件。明细模板使用 `textarea` 时须明确选择 `items`，按完整行输出。飞书不支持在报价明细里再套一层明细。 |
| 其他 | `payment_terms`, `additional_notes`, `preview_url`, `approval_reasons` | 付款条件、报价备注、鉴权后的指定修订预览 URL、中文审批原因。金额或折扣超限时列出实际值和触发该次审批的授权上限。签名图片、客户内部账号、令牌不发送。系统未持久化独立的「原始标价总额」和「特殊条款」，`original_total`、`special_terms` 不参与映射。 |

业务必传：报价号、修订号、客户名、报价币种、含税总额、明细（产品、数量、标价、折扣、净价、行小计）。静态表单支持 `dateInterval`、`input`、`textarea`、`number`、`amount`、`date`、`radio/radioV2`、`contact`、`fieldList`（按上表类型）。静态单选发送审批定义返回的选项标识，展示精确匹配的业务值；不存在或不唯一时不提交。跨币种明细须有明细币种，不换算、不截断。以 Feishu 实际 API 数据格式为准；公式、说明、流水号由飞书负责，不伪造计算。

### 已有模板的合并控件

旧模板没有自定义 ID 时，按当前控件 ID 确认映射。首次预览请同时核对日期、税额正负号、币种和备注的可见范围。

| 业务键 | 控件 | 填充内容 |
| --- | --- | --- |
| `quote_revision` | 单行或多行文本 | 报价编号和 V 加修订号，可同时满足编号与修订必传要求 |
| `validity_period` | 日期区间 `dateInterval` | 仅支持年月日格式，报价日至截止日，含首尾两天，使用配置的本地时区 |
| `price_summary` | 多行文本 | 未映射 `approval_reasons` 时先显示审批原因。逐行显示单价、数量、录入折扣和净价，标价乘数量按币种分别合计，折后税前小计直接读取报价快照 |
| `tax_summary` | 多行文本 | 税种、税率、加减方向、税额和扣减额 |
| `terms_notes` | 多行文本 | 付款条件及报价补充说明。仅在允许将补充说明发送给审批人时选择 |

空联动分组 `{"groups":[]}` 可以正常提交。存在分组规则或其他未识别联动配置时仍阻止提交。

字段和列重排、持有稳定标识的同义改名、新增兼容自定义 ID、普通路由变动不需要重配。发现关键删减、历史标识冲突、类型不兼容、未知必填项会阻止提交。飞书接口不提供可完整重放的条件、表单联动和全部流程路由；无法可靠评估的控件显隐、默认/联动或自选审批/抄送节点会提示让模板维护者处理，不猜测人员或强行发起。模板修改若不能从已公开定义里观察到语义变化，流程维护者仍需复查。设置页「同步生效模板」和每次提交前校验最新定义是最终保护。

## 日常使用与故障处理

- 保存草稿不调用飞书。提交后立即在报价列表显示状态；「审批中」可以看带区分标识的内部预览，不能下载正式文件或修改该修订。退回、撤回后可修改并再次提交。修改已放行报价产生新修订并重新执行授权。
- 只有飞书实例详情明确返回 `APPROVED` 才放行。详情展示实际返回的任务和意见；中间任务通过不是整体批准。撤回用原提交人身份，按实例详情确认结果。飞书管理员须在测试模板允许发起人撤回待审批实例。
- 配置异常或已确认失败：按提示修复模板、账号或应用权限，在原修订安全重试。等待核查：先按同一个提交 UUID 查询。飞书确认不存在且超过核查等待期时，手动「核查并安全重试」才可能用同 UUID、同提交内容重试；如果映射已改变，不用旧表单盲目重发，请先核对飞书。重复任务和事件不会另开轮次。
- 新受控修订的归档由系统按已批准版本渲染，避免把任意上传的 PDF 贴到已批准的版本。历史手工归档及独立上传/导入保持原路。报价审批不提供转发票功能，独立发票流程不受影响。
- 归档沿用现有 `quotation:auto-pdf` 路由及 `FEISHU_RELEASE_ARCHIVE_ENABLED` 开关。缺少获准的归档目的地时显示归档失败，可按原流程修复和重试；不影响已批准版本的本地正式导出。将自定义报价存储目录置于公共媒体路径之外。默认 Nginx 拒绝 `/media/storage/quotation/`，文件走鉴权 API。

## 升级与安全回退

- **先停旧写入和旧归档 worker，再迁移和切换。** 在包含 #493 的主线基准上应用本 PR 完整迁移链至 `quotation.0048_quote_approval_note`。已有正式版本只标记历史放行，不重生成、不补发审批；草稿维持草稿。新建版本即使没有审批记录也不能放行。若本地曾运行未合入的审批原型，先核对实际 migration 和表，不要 `--fake` 迁移原型数据库。
- 更新 Web、worker、beat 和网关后运行 `manage.py register_periodic_tasks`，确保有消费 `quotation_sync`（审批提交/对账）、`quotation_render` 和 `document_archive` 的 worker。审批对账每分钟调度，定义每五分钟核对；实例在丢失回调后仍会重查。请保留并限制对包含报价快照及提交 payload 的审批表的访问，不开启第三方 HTTP 请求体日志。
- 回退优先**停用集成并保留审批数据**，对账已发出的实例。不能把还在途或未放行的报价交给不含审批门禁的旧后端/worker：必须冻结报价正式输出，直到确认待审批修订已隔离。不要为回退重新发布未经核实的历史文件或反向删除审批表。

## 飞书官方接口参考

- [审批概述、权限与 API 清单](https://open.feishu.cn/document/server-docs/approval-v4/approval-overview)
- [读取审批定义](https://open.feishu.cn/document/server-docs/approval-v4/approval/get) · [定义控件](https://open.feishu.cn/document/uAjLw4CM/ukTMukTMukTM/reference/approval-v4/approval/approval-definition-form-control-parameters)
- [创建实例](https://open.feishu.cn/document/server-docs/approval-v4/instance/create) · [实例控件](https://open.feishu.cn/document/uAjLw4CM/ukTMukTMukTM/reference/approval-v4/instance/approval-instance-form-control-parameters) · [查询实例（含 UUID）](https://open.feishu.cn/document/server-docs/approval-v4/instance/get) · [撤回](https://open.feishu.cn/document/server-docs/approval-v4/instance/cancel)
- [按模板订阅事件](https://open.feishu.cn/document/uAjLw4CM/ukTMukTMukTM/reference/approval-v4/approval/subscribe) · [定义更新](https://open.feishu.cn/document/ukTMukTMukTM/uIDO24iM4YjLygjN/event/custom-approval-event) · [实例变化](https://open.feishu.cn/document/ukTMukTMukTM/uIDO24iM4YjLygjN/event/common-event/approval-instance-event)
- [邮箱查 Open ID](https://open.feishu.cn/document/server-docs/contact-v3/user/batch_get_id) · [获取企业信息](https://open.feishu.cn/document/server-docs/tenant-v2/query)
- [桌面端审批单 AppLink](https://open.feishu.cn/document/applink-protocol/supported-protocol/open-an-approval-page)
