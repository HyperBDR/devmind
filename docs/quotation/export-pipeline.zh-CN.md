# 报价单 Excel/PDF 异步导出流水线

报价单文件由后端固定版本快照生成。浏览器不再构造 Excel，也不再把
工作簿上传到同步 PDF 接口。

## 处理流程

1. `POST /api/v1/quotation/quotations/{id}/exports` 固定
   `QuotationVersion`、`QuotationTemplate`、渲染器版本和输出格式。
2. `backend-worker` 从 `quotation_render` 队列读取任务，使用 `openpyxl`
   填充命名区域，并在独立 LibreOffice profile 中转换 PDF。
3. 所有请求格式都成功后，XLSX/PDF 才会保存为独立 `DocumentAsset`。
4. 手动指定归档时，数据库提交后再把每个资产投递到 `quotation_sync` 队列。
5. 同步任务通过 `StorageRouter` 解析固定 `StorageMount`，上传飞书并更新
   `DocumentReplica`。上传失败不会重新渲染，也不会删除本地资产。

导出 API 的请求 `formats` 与响应 `assets[].format` 均使用 `xlsx` 或
`pdf`；附件合并后的资产格式为 `merged_pdf`。数据库中的 Excel 资产类型仍为
`excel`；API 序列化和任务复用检查负责转换，不需要迁移已有资产。

渲染任务只执行当前代码支持的 renderer 版本。部署升级后仍滞留在队列中的
旧 renderer 任务会以 `renderer_version_unsupported` 失败；重新提交导出请求
会按当前版本创建新的固定任务，避免用新实现生成却标记成旧版本的文件。

任务状态包括 `queued`、`rendering_excel`、`converting_pdf`、
`upload_queued`、`uploading`、`completed`、`render_failed` 和
`upload_failed`。`upload_failed` 可调用
`POST /api/v1/quotation/exports/{job_id}/retry-upload` 单独重试。

## 正式 PDF 自动归档（#442 / #443）

报价单首次正式生成时自动创建 PDF 导出任务；Invoice 首次开票或正式修订
后直接归档已保存的该版 PDF。草稿、预览、下载和迁移都不会触发自动上传。
报价列表不再提供手动飞书上传按钮；查看、下载和失败重试保留。

发票自动归档、报价单自动归档的渲染和上传都使用 `document_archive` 队列。
切换版本时旧 Worker 只消费原有队列，新 Worker 启动后接收积压的归档任务。
自定义 Worker 队列列表也需加入 `document_archive`。

正式 Compose 部署默认在运行时初始化这五个归档挂载，优先复用原有的
飞书手动上传连接，并保留已有挂载，不覆盖、不补传旧单据。只使用线上已有的
飞书凭据。开发 Compose 默认不启用此功能；独立环境可用
`FEISHU_RELEASE_ARCHIVE_ENABLED=false` 关闭发版默认配置。

| `scope_key` | 目标目录 |
|---|---|
| `quotation:auto-pdf` | 报价单固定目录 |
| `invoice:hk:latest` | 香港主体最新版 |
| `invoice:hk:history` | 香港主体历史版 |
| `invoice:sg:latest` | 新加坡主体最新版 |
| `invoice:sg:history` | 新加坡主体历史版 |

发版默认按票面 Seller 将 `OnePro Cloud Limited` 归到香港（`hk`），
将 `OnePro Cloud Pte. Ltd.` 归到新加坡（`sg`）。
`INVOICE_FEISHU_ISSUERS` 可按票面全称显式补充或覆盖映射，例如：

```bash
INVOICE_FEISHU_ISSUERS='{"Example HK Limited":"hk","Example Singapore Pte. Ltd.":"sg"}'
```

只做首尾空格和大小写归一后精确匹配。缺失或重复挂载不会回退到默认目录。
同一主体的最新版和历史版必须是不同文件夹、使用同一飞书连接。
发版指定目录是系统自动归档的固定出口：有原有单据操作权限的用户无需
单独取得这些目录的系统上传授权，手动上传和自定义目录权限保持不变。
测试单据仍需验证线上连接对目标目录有读取、上传、移动权限；部署初始化
不访问飞书。专用输出目录不会被定时任务当作导入源。

Invoice 先确认新版文件已上传并登记文件 ID，再移动该单据有明确关联的
已上传旧版；更换卖方时，旧版仍移动到原卖方的历史目录。不覆盖或删除
旧 PDF，也不扫描存量、不做批量补传。失败后从列表重试：
新版未上传时重试原 PDF；新版已上传时只补做历史移动。上传结果不明时
重试会先核对原目录中是否有相同 PDF，不会盲目传第二份。旧版上传回执丢失
时，由新版归档任务在原主体目录核对旧 PDF；匹配后补记文件 ID，再移入旧版
历史目录。找不到匹配文件时保持待归档，不上传或移动未经确认的旧文件。

## 部署

统一的 Backend Worker 使用 Docker target `backend-render`，其中包含
Excel/PDF 解析依赖、LibreOffice Calc、Noto CJK 和 Liberation 字体，并
同时消费 `backend`、`quotation_sync`、`quotation_excel`、
`quotation_pdf`、`quotation_render` 和 `document_archive` 队列。API 与调度器镜像不安装
LibreOffice。OCR 仍由可选的独立 Worker 处理。

renderer 版本由代码实现固定，并自动参与导出幂等键，不能通过环境变量
覆盖。渲染行为变化时必须随代码递增版本常量。

v16 对手工报价和导入后的修订版 PDF 按页内空间调整区块间距。
已保存的正式版本在详情和未改动的编辑页复用导出任务的 PDF。
表单有未保存的修改时，编辑页继续使用实时预览。
下载的 XLSX 沿用原版式，导入首版仍使用原始工作簿。

API 与 Worker 必须使用同一发布版本；本地挂载也必须指向同一个 Orca
工作区。切换挂载后重启 Worker，使进程重新加载代码，并确保镜像依赖
与该版本匹配。

关键配置：

- `QUOTATION_SOFFICE_BINARY`：默认 `soffice`。
- `QUOTATION_RENDER_TIMEOUT_SECONDS`：单次转换硬超时，默认 120 秒。
- `QUOTATION_RENDER_CONCURRENCY`：跨 Worker 进程的 LibreOffice 最大并发
  数，默认 1。转换槽位使用共享存储文件锁协调；槽位繁忙时任务释放 Worker
  子进程并延迟重试。
- `QUOTATION_RENDER_RETRY_SECONDS`：转换槽位繁忙时的重试间隔，默认 10 秒。
- `CELERY_CONCURRENCY`：统一 Worker 的总并发数，可根据普通任务和文档解析
  吞吐调整，不再直接决定 LibreOffice 并发数。
- `QUOTATION_MAX_TEMPLATE_BYTES`、`QUOTATION_MAX_TEMPLATE_EXPANDED_BYTES`：
  输入模板的压缩体积和展开体积上限。
- `QUOTATION_MAX_PDF_BYTES`：输出 PDF 上限。
- `QUOTATION_MAX_SIGNATURE_BYTES`：快照签名图片解码后的大小上限。
- `QUOTATION_STORAGE_ROUTER_ENABLED` 与
  `QUOTATION_DOCUMENT_REPLICA_ENABLED`：控制固定目录归档能力。

生产环境升级顺序：先迁移数据库，再启动 API 和统一 Backend Worker。
Worker 或飞书不可用时，API 仍可启动并处理同步请求以外的业务；飞书失败
的导出仍可从本地资产下载。

## 模板约定

模板必须是无宏、无外部连接的 `.xlsx`，包含 `Quotation` 工作表及后端
校验的命名区域。模板内容哈希必须与 `QuotationTemplate.content_hash`
一致。Fresh deploy 在首次导出时创建并激活标准模板；自定义模板应作为
新的不可变版本登记，旧版本只归档、不覆盖。

标准模板 v2 增加 `tax_label` 与 `vat_rate` 命名区域。升级环境首次导出时
只会把内容指纹匹配的标准模板 v1 归档并激活 v2；已激活的同名或异名
自定义模板均不受影响。

管理员可通过 `POST /api/v1/quotation/templates` 以 multipart 方式上传
`name`、`version`、`status` 与 `file`。后端会在登记前执行完整模板校验；
激活新版本时，已有活动模板自动转为归档状态。`GET` 同一路径可查看模板
版本清单。

## 故障排查

- 长时间停在 `queued`：确认 `backend-worker` 正在消费
  `quotation_render`，并检查 Redis 连接。
- `renderer_version_unsupported`：先核对 API 与 Worker 的代码挂载、
  发布版本及进程实际加载的版本；对齐并重启后重新点击下载。不要修改
  旧任务固定的 renderer 版本，也不要跳过版本校验。
- `libreoffice_timeout`：检查 Worker 内存、字体和输入模板；任务最多自动
  重试一次。
- `libreoffice_busy`：所有转换槽位均被占用；任务会保持可重试状态并自动
  延迟重试，不需要人工重新提交导出。
- `template_*`：属于数据或模板错误，不自动重试；校验工作表、命名区域、
  宏、外部连接和文件哈希。
- `upload_failed`：检查 `StorageConnection`、`StorageMount` 和飞书权限，
  修复后只调用 retry-upload；不要重新提交渲染任务。
- Worker 渲染失败：在 Backend Worker 容器内非交互执行
  `soffice --headless --version`，并确认 `/opt/storage` 可写。
- `GET /api/v1/quotation/metrics/exports`：查看共享缓存记录的渲染与归档
  成功、失败、重试次数及累计耗时；结构化日志同时包含任务级耗时与稳定
  错误码。

旧 Gotenberg 服务、`GOTENBERG_*` 配置、浏览器 ExcelJS 生成器以及
`/pdf/from-excel`、`/pdf/from-html` 同步接口已随前端切换一并移除。
