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
| 04 | RDS Multi-AZ Failover (`ForceFailover`) | `/db` phục hồi trong `≤ 180s`, `/health` vẫn phản hồi qua ALB; giữ nguyên vé cũ, tạo vé mới & idempotency không trùng vé. | `…` | HTTP `10x 2xx`: `…s` · RDS Event: `…s` | `…` | `EXP-04_…`, `exp04-rds-failover.csv` |
| 05 | SSM `slow-db.json` (TTL `120s`, `pg_sleep(2)`) | `/db` trên EC2 tác động trả lỗi kiểm soát (`503`/timeout) có log nhận diện; `/health` và EC2 còn lại khỏe; p95 phục hồi sau TTL/rollback. | `…` | Phục hồi p95/TTL: `…s` | `…` | `EXP-05_…`, `exp05-slow-db.csv` |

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

- **Người thực hiện / UTC / Region / Account / Commit:** Phan Tiến Đạt (`24110195`) · `YYYY-MM-DDTHH:MM:SSZ` · `us-east-1` · `<ACCOUNT_ID>` · `<COMMIT>`
- **Mục tiêu, AZ & trạng thái đầu phiên:** RDS `basic-chaos-pg` Multi-AZ (Primary AZ: `…` → Standby AZ: `…`), ASG `2/2 Healthy`.
- **Giả thuyết, ngưỡng đạt & điều kiện dừng:** `/db` phục hồi `≤ 180s`, `/health` giữ `200`, tra cứu được vé cũ, tạo vé mới & gửi lặp idempotent không tạo vé trùng. Không tiêm lỗi khác khi failover đang chạy.
- **Timeline (UTC):** Baseline `…` → `ForceFailover` `…` → RDS Event bắt đầu/kết thúc `…` → Phục hồi `10x 2xx`: `…` → Xác minh dữ liệu `…` → Kết thúc `…`.
- **Số liệu đo (`exp04-rds-failover.csv`):** `/health` `…%` · `/db` `…%` (`2xx`: `…`, `5xx`: `…`, Timeout: `…`, p95: `… ms`) · Vé cũ trước lỗi: `…` (tra cứu OK) · Vé mới sau failover: `…` (idempotency OK).
- **Kết luận, bài học & minh chứng:** *(Đạt/Chưa đạt)* · Ảnh: `EXP-04_…_dashboard.png`, RDS Events, xác minh vé trên web Végo.

## Phiên chạy EXP-05 — Truy vấn DB chậm có TTL (SSM `slow-db.json`)

- **Người thực hiện / UTC / Region / Account / Commit:** Phan Tiến Đạt (`24110195`) · `YYYY-MM-DDTHH:MM:SSZ` · `us-east-1` · `<ACCOUNT_ID>` · `<COMMIT>`
- **Mục tiêu, AZ & trạng thái đầu phiên:** EC2 `<i-...>` tại `us-east-1b` · `sleep_seconds=2`, `ttl_seconds=120` (`CommandId`: `…`).
- **Giả thuyết, ngưỡng đạt & điều kiện dừng:** `/db` trên EC2 tác động trả lỗi kiểm soát (`503`/timeout) có log nhận diện; `/health` và EC2 còn lại giữ ổn định; p95 phục hồi sau TTL/rollback.
- **Timeline (UTC):** Baseline `…` → Bật `slow-db.json` `…` → Triệu chứng `503`/p95 tăng `…` → Hết TTL/Rollback `…` → p95 về mức nền `…`.
- **Số liệu đo (`exp05-slow-db.csv`):** `/health` `5xx`: `…` · `/db` lỗi `503`: `…`, p95 trong lỗi: `… ms`, p95 sau phục hồi: `… ms` · Thời gian tự phục hồi: `…s`.
- **Kết luận, bài học & minh chứng:** *(Đạt/Chưa đạt)* · Ảnh: `EXP-05_…_dashboard.png`, SSM Command, log ứng dụng nhận diện lỗi.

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
- **Tài khoản Lab Đạt (`4310-7462-2277`):** `Used $… of $50` (chụp lúc `…`, ảnh `tuan-04/minh-chung/…`).
- **Kiểm kê tài nguyên sau dọn:** CloudFormation `DELETE_COMPLETE`, EC2 Instances/Volumes/EIPs = `0`, RDS Instances/Snapshots = `0`, ALB/Target Groups = `0`, CloudWatch Dashboard & Lambda thử nghiệm đã xóa sạch.
