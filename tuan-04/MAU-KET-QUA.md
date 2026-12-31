# Kết quả chạy chính thức và chi phí cuối đợt — Tuần 4

- **Nhóm thực hiện (`Owner`):** `24110226-24110195` (Phạm Quốc Huy `24110226` · Phan Tiến Đạt `24110195`)
- **Vùng triển khai:** `us-east-1` · **Tag dự án:** `Project=basic-chaos-engineering`
- **Cấu hình hạ tầng chính thức:** [ha-tang/full-stack.yaml](ha-tang/full-stack.yaml) — ALB Target Group health check `5s / 4s / 2`, ASG `2/2/3` (`t3.micro`, 2 AZ), RDS PostgreSQL Multi-AZ (`db.t4g.micro`, `20 GiB gp3`), Végo `v1.1.1`.
- **Git commit trước khi chạy:** `c29bdc9` *(cập nhật nếu có commit mới trước phiên lab)*

## Tổng hợp 5 thí nghiệm chính thức

| ID | Kịch bản | Giả thuyết và ngưỡng đã chốt | Tỷ lệ 2xx và p95 trước/trong/sau (`/db`) | Thời gian phục hồi | Kết luận và bài học | Minh chứng |
| --- | --- | --- | --- | --- | --- | --- |
| 01 | Stop EC2 (Lambda `StopInstances`) | Target còn lại nhận tải; `/db` đạt `≥ 99%` trong 5p sau lỗi (nhờ health check `5s/4s/2`); ASG về đủ `2/2 Healthy` trong `≤ 5 phút`. | `…` | HTTP `10x 2xx`: `…s` · ASG `2/2`: `…s` | `…` | `EXP-01_…`, `exp01-stop-ec2.csv` |
| 02 | SSM Stop App (`event-tickets.service`) | ALB loại target lỗi (ELB health check), ASG thay máy trong `≤ 5 phút`; `/db` đạt `≥ 99%` trong 5p sau lỗi, `0` timeout. | `…` | HTTP `10x 2xx`: `…s` · ASG `2/2`: `…s` | `…` | `EXP-02_…`, `exp02-ssm-stop-app.csv` |
| 03 | Mất tầng ứng dụng 1 AZ (ASG `EnterStandby` 2 phút) | `/db` đạt `≥ 99%` trong 2 phút Standby (ghi riêng lúc drain); sau `ExitStandby` cân bằng lại `2/2` ở 2 AZ. | `…` | HTTP `10x 2xx`: `…s` · Rollback: `…s` | `…` | `EXP-03_…`, `exp03-az-standby.csv` |
| 04 | RDS Multi-AZ Failover (`ForceFailover`) | `/db` phục hồi trong `≤ 180s`, `/health` vẫn phản hồi qua ALB; giữ nguyên vé cũ, tạo vé mới & idempotency không trùng vé. | Toàn phiên `98.94%` (`1030/1041`); trước `100%` (`593ms`) / trong `42/53` (`849ms`) / sau `100%` (`958/958`, `615ms`) | HTTP `10x 2xx`: **`30.42s`** · RDS Event: **`34s`** | **ĐẠT:** `/db` tự hồi phục nhanh (`30.42s ≤ 180s`), `/health` `99.90%`, bảo toàn vé cũ & idempotency đặt vé mới. | `EXP-04_20261231-151900Z_dashboard.png`, `EXP-04_rds-events.png`, `exp04-rds-failover.csv`, `exp04-lambda-inject.json`, `exp04-lambda-status.json` |
| 05 | SSM `slow-db.json` (TTL `120s`, `pg_sleep(2)`) | `/db` trên EC2 tác động trả lỗi kiểm soát (`503`/timeout) có log nhận diện; `/health` và EC2 còn lại khỏe; p95 phục hồi sau TTL/rollback. | Trong lỗi `30/61` (`31` lỗi `503` trên 1 EC2, p95 `2102ms`); sau TTL `99.66%` (`0` lỗi `503`, p95 `639ms`); `/health` trong lỗi `100%` (`61/61`, `0` 5xx) | Phục hồi TTL: **`121.58s`** *(khớp `120s`)* + Rollback SSM OK | **ĐẠT:** Lỗi `503` (`sqlstate=57014`) cô lập trên đúng 1 EC2, `/health` không bị kéo sập, tự hồi phục theo TTL và rollback sạch. | `EXP-05_20261231-163712Z_dashboard.png`, `exp05-ssm-slow-db.csv`, `exp05-lambda-inject.json`, `exp05-lambda-rollback.json`, `exp05-app-journalctl.log` |

---

## Phiên chạy EXP-01 — Stop EC2 (`StopInstances`)

- **Người thực hiện / UTC / Region / Account / Commit:** Phạm Quốc Huy (`24110226`) · `YYYY-MM-DDTHH:MM:SSZ` · `us-east-1` · `<ACCOUNT_ID>` · `<COMMIT>`
- **Mục tiêu, AZ & trạng thái đầu phiên:** EC2 `<i-...>` tại `us-east-1b` · ASG `2/2/3` (`2/2 InService`), ALB `2/2 Healthy` (`5s/4s/2`), RDS Multi-AZ `Available`.
- **Giả thuyết, ngưỡng đạt & điều kiện dừng:** `/db` `≥ 99%` trong 5p sau lỗi, ASG thay máy về đủ `2/2 Healthy` `< 300s`. Dừng ngay nếu `0` target khỏe hoặc vượt `300s`.
- **Timeline (UTC):** Baseline `…` → Tiêm lỗi `…` (`run_id`: `…`) → Triệu chứng `…` → Phục hồi `10x 2xx`: `…` → ASG `2/2 Healthy`: `…` → Kết thúc `…`.
- **Số liệu đo (`exp01-stop-ec2.csv`):** Tổng req `…` · `2xx`: `…` · `5xx`: `…` · Timeout: `…` · p50/p95: `… ms / … ms` · Target khỏe min: `1/2`.
- **Kết luận, bài học & minh chứng:** *(Đạt/Chưa đạt, so sánh với Tuần 3 `15s` interval: `39.8s` / `96.39%`)* · Ảnh: `EXP-01_…_dashboard.png`, ASG Activity, Lambda log.

## Phiên chạy EXP-02 — SSM Stop App (`event-tickets.service`)

- **Người thực hiện / UTC / Region / Account / Commit:** Phạm Quốc Huy (`24110226`) · `YYYY-MM-DDTHH:MM:SSZ` · `us-east-1` · `<ACCOUNT_ID>` · `<COMMIT>`
- **Mục tiêu, AZ & trạng thái đầu phiên:** EC2 `<i-...>` tại `us-east-1b` · OS sống, dừng `event-tickets.service` qua SSM (`CommandId`: `…`).
- **Giả thuyết, ngưỡng đạt & điều kiện dừng:** ALB loại target lỗi (ELB health check), ASG thay máy `< 300s`, `/db` `≥ 99%` trong 5p sau lỗi. Dừng ngay nếu `0` target khỏe hoặc vượt `300s`.
- **Timeline (UTC):** Baseline `…` → Tiêm lỗi `…` → Triệu chứng `…` → Phục hồi `10x 2xx`: `…` → ASG `2/2 Healthy`: `…` → Kết thúc `…`.
- **Số liệu đo (`exp02-ssm-stop-app.csv`):** Tổng req `…` · `2xx`: `…` · `5xx`: `…` · Timeout: `…` · p50/p95: `… ms / … ms`.
- **Kết luận, bài học & minh chứng:** *(Đạt/Chưa đạt, so sánh với Tuần 3 `15s` interval: `23.3s` / `96.50%`)* · Ảnh: `EXP-02_…_dashboard.png`, SSM Command, ASG Activity.

## Phiên chạy EXP-03 — Mô phỏng mất tầng ứng dụng 1 AZ (ASG `EnterStandby` 2 phút)

- **Người thực hiện / UTC / Region / Account / Commit:** Phạm Quốc Huy (`24110226`) · `YYYY-MM-DDTHH:MM:SSZ` · `us-east-1` · `<ACCOUNT_ID>` · `<COMMIT>`
- **Mục tiêu, AZ & trạng thái đầu phiên:** EC2 `<i-...>` tại `us-east-1b` · ASG `Min=2, Desired=2, Max=3`.
- **Giả thuyết, ngưỡng đạt & điều kiện dừng:** `/db` `≥ 99%` trong 2 phút Standby (ghi riêng lúc drain), rollback `ExitStandby` trả về `2/2` ở 2 AZ. *Giới hạn:* chỉ mô phỏng mất tầng ứng dụng ở 1 AZ, không mô phỏng sự cố mạng/RDS toàn AZ vật lý.
- **Timeline (UTC):** Baseline `…` → `EnterStandby` `…` → `ExitStandby` `…` → Cân bằng `2/2 Healthy`: `…` → Kết thúc `…`.
- **Số liệu đo (`exp03-az-standby.csv`):** Tổng req `…` · `2xx`: `…` · `5xx`: `…` · Timeout: `…` · p50/p95: `… ms / … ms` · Ảnh hưởng lúc drain: `…`.
- **Kết luận, bài học & minh chứng:** *(Đạt/Chưa đạt)* · Ảnh: `EXP-03_…_dashboard.png`, Target Group theo AZ, Lambda inject/rollback log.

## Phiên chạy EXP-04 — RDS Multi-AZ Failover (`ForceFailover=True`)

- **Người thực hiện / UTC / Region / Account / Commit:** Phan Tiến Đạt (`24110195`) · `2026-12-31T15:19:00Z` · `us-east-1` · `431074622277` · `95e5f39`
- **Mục tiêu, AZ & trạng thái đầu phiên:** RDS `basic-chaos-pg` Multi-AZ (VPC `vpc-01acbcde7c8f166b1`, Primary AZ: `us-east-1a` → Standby AZ: `us-east-1b`), ASG `2/2 Healthy` (`5s/4s/2`).
- **Giả thuyết, ngưỡng đạt & điều kiện dừng:** `/db` phục hồi `≤ 180s`, `/health` giữ `200`, tra cứu được vé cũ, tạo vé mới & gửi lặp idempotent không tạo vé trùng. Không tiêm lỗi khác khi failover đang chạy.
- **Timeline (UTC):** Baseline `15:02–15:07Z` (`0` 5xx) → `ForceFailover` `15:19:00Z` (`run_id: sc04-d06656d2`) → RDS Event `15:19:13Z` started / `15:19:37Z` restarted / `15:19:47Z` completed (`34s`) → Phục hồi HTTP `10x 2xx`: **`30.42s`** → Xác minh `status` `15:24:29Z` (`primary_az: us-east-1b`, `available`) & kiểm tra dữ liệu vé OK.
- **Số liệu đo (`exp04-rds-failover.csv`):** `/health` **`99.90%`** (`1041/1042`) · `/db` **`98.94%`** (`2xx`: `1030`, `503`: `9`, `net_err`: `2`, p95 trước/trong/sau: `593.4 / 849.3 / 614.7 ms`; sau `15:20Z` đạt `958/958 = 100%`) · Vé cũ trước lỗi: tra cứu OK · Vé mới sau failover: ghi DB & idempotency OK.
- **Kết luận, bài học & minh chứng:** **ĐẠT** (rất ổn định so với Tuần 3 `22.2s`). Đầu ra Lambda & RDS Events lưu tại [exp04-lambda-inject.json](ket-qua/exp04-lambda-inject.json), [exp04-lambda-status.json](ket-qua/exp04-lambda-status.json); ảnh [EXP-04_20261231-151900Z_dashboard.png](minh-chung/EXP-04_20261231-151900Z_dashboard.png), [EXP-04_rds-events.png](minh-chung/EXP-04_rds-events.png).

## Phiên chạy EXP-05 — Truy vấn DB chậm có TTL (SSM `slow-db.json`)

- **Người thực hiện / UTC / Region / Account / Commit:** Phan Tiến Đạt (`24110195`) · `2026-12-31T16:37:12Z` · `us-east-1` · `431074622277` · `95e5f39`
- **Mục tiêu, AZ & trạng thái đầu phiên:** EC2 `i-025704368866d7d30` (`ip-10-42-2-128.ec2.internal`) tại `us-east-1b` · `sleep_seconds=2`, `ttl_seconds=120` · SSM Inject `CommandId`: `a642305e-4494-42a2-b123-afe1e4bb0e7e` · SSM Rollback `CommandId`: `86ecc7d7-8013-4f40-a009-fc2fc63f0a2c`.
- **Giả thuyết, ngưỡng đạt & điều kiện dừng:** `/db` trên EC2 tác động trả lỗi kiểm soát (`503`/timeout) có log nhận diện; `/health` và EC2 còn lại giữ ổn định; p95 phục hồi sau TTL/rollback.
- **Timeline (UTC):** Bật `slow-db.json` `16:37:12Z` (`run_id: sc05-cb5e378f`, `expires_utc: 16:39:13Z`) → Triệu chứng `503`/p95 tăng `16:37:15Z–16:39:12Z` → Hết TTL tự hồi phục ở **`121.58s`** → Chạy Rollback chủ động `16:43:39Z` (`run_id: sc05-bf9aa30f`) xác nhận xóa sạch file & p95 về nền `639.0 ms`. *(File CSV chứa 2 lượt chạy liên tiếp do lượt đầu chưa ghi hình demo.)*
- **Số liệu đo (`exp05-ssm-slow-db.csv`):** `/health` trong cửa sổ lỗi: **`0` lỗi `5xx` (`61/61 = 100%`, p95 `575.7 ms`)** · `/db` trong lỗi: `31` lỗi `503` chỉ trên `ip-10-42-2-128.ec2.internal`, p95 trong lỗi `2101.7 ms`, p95 sau phục hồi `639.0 ms` (`0` lỗi `503`) · Thời gian tự phục hồi: **`121.58s`**.
- **Kết luận, bài học & minh chứng:** **ĐẠT** (khớp sát `TTL 120s`, cô lập hoàn toàn `/health` và AZ còn lại). Lưu đầy đủ [exp05-lambda-inject.json](ket-qua/exp05-lambda-inject.json), [exp05-lambda-rollback.json](ket-qua/exp05-lambda-rollback.json), [exp05-app-journalctl.log](ket-qua/exp05-app-journalctl.log) (`sqlstate=57014 slow_query_injected=true`) và ảnh [EXP-05_20261231-163712Z_dashboard.png](minh-chung/EXP-05_20261231-163712Z_dashboard.png).

---

## Chi phí cuối đợt (AWS Learner Lab)

| Dịch vụ | Nguồn số liệu và kỳ đo | Chi phí (USD) | Ghi chú |
| --- | --- | ---: | --- |
| EC2 (`t3.micro` × 2–3) và EBS (`gp3` 8 GiB) | Learner Lab Budget / ước tính theo giờ chạy (Tuần 1–4) | `…` | Tắt/xóa cuối mỗi phiên lab |
| ALB (`basic-chaos-alb`) | Learner Lab Budget / ước tính theo giờ chạy | `…` | Không dùng NAT Gateway |
| RDS Multi-AZ (`db.t4g.micro`, `20 GiB gp3`) và snapshot | Learner Lab Budget / ước tính theo giờ chạy | `…` | `DeletionPolicy: Delete`, `0` snapshot sót |
| CloudWatch, Lambda, SSM, S3 và tài nguyên khác | Learner Lab Budget / ước tính | `…` | `MonitoringInterval: 0`, không dùng AWS FIS |
| **Tổng chi phí thực tế (Learner Lab)** | **Mục `Used $X of $50` tại thời điểm `YYYY-MM-DD HH:MM UTC+7`** | **`…`** | Kèm ảnh ngân sách & ảnh kiểm kê tài nguyên trống |

- **Tài khoản Lab Huy (`7908-8178-9221`):** `Used $… of $50` (chụp lúc `…`, ảnh `tuan-04/minh-chung/…`).
- **Tài khoản Lab Đạt (`4310-7462-2277`):** `Used $0.3 of $50` (chụp lúc `01/01/2027 00:20 UTC+7` trên trang Learner Lab sau khi `DELETE_COMPLETE` & `End Lab`; lưu ý Learner Lab có độ trễ cập nhật số dư ngắn; ảnh [BUDGET-DAT_learner-lab-final.png](minh-chung/BUDGET-DAT_learner-lab-final.png), [CLEANUP-DAT_cfn-delete-complete.png](minh-chung/CLEANUP-DAT_cfn-delete-complete.png), `CLEANUP-DAT_resources-empty1..3.png`).
- **Kiểm kê tài nguyên sau dọn:** CloudFormation `DELETE_COMPLETE`, EC2 Instances/Volumes/EIPs = `0`, RDS Instances/Snapshots = `0`, ALB/Target Groups = `0`, CloudWatch Dashboard & Lambda thử nghiệm đã xóa sạch.
