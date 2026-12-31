# Kết quả chạy chính thức Tuần 4 — Phan Tiến Đạt (`24110195`)

- **Ngày thực hiện:** `31/12/2026` · **Vùng:** `us-east-1` · **Account ID:** `431074622277` · **Git commit trước khi chạy:** `95e5f39`
- **Hạ tầng triển khai:** 1-Click CloudFormation [tuan-04/ha-tang/full-stack.yaml](../ha-tang/full-stack.yaml) (stack `basic-chaos-week4`, VPC `vpc-01acbcde7c8f166b1`), ALB Target Group health check **`5s / 4s / 2`**, gói Végo `v1.1.1` đã xác minh `AppArtifactSha256` (`e1869c14...381a7`), ASG `basic-chaos-asg` (`2/2/3`, Group Metrics `1Minute`), RDS PostgreSQL Multi-AZ private `basic-chaos-pg`.
- **Kiểm tra đầu phiên:** `init-db` thành công qua SSM Run Command, `GET /health` & `GET /db` trả `200 OK`, Lambda `basic-chaos-check-targets` trả `"ready": true` (2 EC2 `Online`/`Healthy`: `ip-10-42-1-63.ec2.internal` ở `us-east-1a` & `ip-10-42-2-128.ec2.internal` / `i-025704368866d7d30` ở `us-east-1b`), CloudWatch Dashboard `basic-chaos-week4` lưu tại [cloudwatch-dashboard-week4-dat.json](cloudwatch-dashboard-week4-dat.json).

## Bảng tổng hợp số liệu thực đo chính thức (Baseline + EXP-04 & EXP-05)

| Bài đo | Thời điểm tiêm lỗi (UTC) | `/db` Thành công (toàn phiên) | `/db` p95 (trước / trong / sau) | Phục hồi (`/db` `10x 2xx`) | `/health` Thành công | Tệp dữ liệu & Đầu ra Lambda |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| **Baseline (5 phút)** | `15:02–15:07Z` | **97.86%** (`229/234`, **`0` 5xx**, `5` net_err) | `p50 576.2 / p95 1874.5 ms` | `0.0s` | **98.29%** (`230/234`, `0` 5xx) | [baseline-5m-dat.csv](baseline-5m-dat.csv), [BASELINE-DAT](../minh-chung/BASELINE-DAT_20261231_dashboard.png) |
| **EXP-04 · RDS Multi-AZ `ForceFailover`** | `15:19:00Z` (`sc04-d06656d2`, `1a → 1b`) | **98.94%** (`1030/1041`, `9` 503 + `2` net_err) | `593.4 / 849.3 / 614.7 ms` | **`30.42s`** *(RDS Event: `34s`)* — **ĐẠT (`≤ 180s`)** | **99.90%** (`1041/1042`) | [exp04-rds-failover.csv](exp04-rds-failover.csv), [exp04-lambda-inject.json](exp04-lambda-inject.json), [exp04-lambda-status.json](exp04-lambda-status.json) |
| **EXP-05 · SSM `slow-db.json` (`TTL 120s`, `sleep=2s`)** | `16:37:12Z` *(rollback `16:43:39Z`, `sc05-cb5e378f`)* | **95.76%** (`1559/1628`, `0` timeout; trong lỗi: `31` lỗi `503` trên 1 EC2) | `p95 trong lỗi: 2101.7 ms` → `sau TTL: 639.0 ms` | **`121.58s`** *(khớp `TTL 120s`)* — **ĐẠT** | **99.75%** *(trong lỗi: **`61/61 = 100%`**, `0` 5xx)* | [exp05-ssm-slow-db.csv](exp05-ssm-slow-db.csv), [exp05-lambda-inject.json](exp05-lambda-inject.json), [exp05-lambda-rollback.json](exp05-lambda-rollback.json), [exp05-app-journalctl.log](exp05-app-journalctl.log) |

## Đối chiếu đầu ra Lambda, RDS Events & Log ứng dụng

1. **EXP-04 — RDS Multi-AZ `ForceFailover`:**
   - **Inject (`15:19:00Z`):** `run_id = sc04-d06656d2`, xác minh cùng VPC `vpc-01acbcde7c8f166b1`, `primary_az_before = us-east-1a`, `secondary_az_before = us-east-1b` ([exp04-lambda-inject.json](exp04-lambda-inject.json)).
   - **RDS Events (`exp04-lambda-status.json` lúc `15:24:29Z`):**
     - `15:19:13Z`: `Multi-AZ instance failover started.`
     - `15:19:37Z`: `DB instance restarted`
     - `15:19:47Z`: `Multi-AZ instance failover completed` (`primary_az = us-east-1b`, `secondary_az = us-east-1a`, tổng thời gian RDS Event = `34s`).
   - **Số liệu trước/trong/sau:** Trước `15:19:00Z` đạt `30/30` (`100%`); trong cửa sổ `15:19:00Z–15:20:00Z` có `9` lỗi `503` + `2` net_err; sau `15:20:00Z` đạt **`958/958` (`100.00%`, `0` lỗi)**. Tra cứu vé cũ đặt trước failover thành công, đặt vé mới & kiểm tra idempotency không sinh vé trùng.
   - **Minh chứng:** [EXP-04_20261231-151900Z_dashboard.png](../minh-chung/EXP-04_20261231-151900Z_dashboard.png), [EXP-04_rds-events.png](../minh-chung/EXP-04_rds-events.png).

2. **EXP-05 — SSM `slow-db.json` có TTL + Rollback chủ động:**
   - *(Ghi chú: File `exp05-ssm-slow-db.csv` chứa 2 lượt tiêm lỗi liên tiếp do lượt đầu chưa bấm quay màn hình demo; lượt 2 ghi hình đầy đủ bắt đầu lúc `16:37:12Z`.)*
   - **Inject (`16:37:12Z`):** `run_id = sc05-cb5e378f`, mục tiêu `i-025704368866d7d30` (`us-east-1b`), **`ssm_command_id = a642305e-4494-42a2-b123-afe1e4bb0e7e`**, ghi nguyên tử `/etc/event-tickets/slow-db.json` (`0640 root:eventtickets`, giữ nguyên thư mục `0750`), `sleep_seconds = 2.0`, `expires_utc = 2026-12-31T16:39:13Z` ([exp05-lambda-inject.json](exp05-lambda-inject.json)).
   - **Trong cửa sổ lỗi (`16:37:12Z – 16:39:15Z`):** `/db` phát sinh `31` lỗi `503` (`p95 = 2101.7 ms`) cô lập trên 1 EC2 (`ip-10-42-2-128.ec2.internal`), trong khi **`/health` đạt `61/61` (`100.00%`, `0` lỗi `5xx`, `p95 = 575.7 ms`)**. Sau hết TTL (`> 16:39:15Z`), `/db` về `0` lỗi `503` (`582/584`, `p95 = 639.0 ms`).
   - **Rollback chủ động (`16:43:39Z`):** `run_id = sc05-bf9aa30f`, đối chiếu khớp khóa SSM & `inject_command_status = Success`, **`ssm_command_id = 86ecc7d7-8013-4f40-a009-fc2fc63f0a2c`** xóa sạch `/etc/event-tickets/slow-db.json` ([exp05-lambda-rollback.json](exp05-lambda-rollback.json)).
   - **Log ứng dụng (`journalctl`):** Xác nhận rõ từng cặp `INFO slow_query_injected=true sleep_seconds=2.0` → `WARNING database_unavailable sqlstate=57014 slow_query_injected=true` sau `1.5s` (`statement_timeout`) tại [exp05-app-journalctl.log](exp05-app-journalctl.log) và ảnh [EXP-05_20261231-163712Z_dashboard.png](../minh-chung/EXP-05_20261231-163712Z_dashboard.png).

## Chi phí & Dọn dẹp cuối phiên

- **Ngân sách Learner Lab (`4310-7462-2277`):** `Used $0.3 of $50` (ghi nhận tại thời điểm kết thúc phiên `01/01/2027 00:20 UTC+7` trên trang Learner Lab; lưu ý Learner Lab có độ trễ cập nhật số dư ngắn sau khi `End Lab`).
- **Minh chứng dọn sạch:** Đã xóa Dashboard, 3 hàm Lambda, 3 tham số SSM, RDS `basic-chaos-pg` và stack `basic-chaos-week4` (`DELETE_COMPLETE`), xác nhận EC2/RDS/ALB/Volumes/EIPs trống hoàn toàn tại [CLEANUP-DAT_cfn-delete-complete.png](../minh-chung/CLEANUP-DAT_cfn-delete-complete.png), [CLEANUP-DAT_resources-empty1.png](../minh-chung/CLEANUP-DAT_resources-empty1.png), [CLEANUP-DAT_resources-empty2.png](../minh-chung/CLEANUP-DAT_resources-empty2.png), [CLEANUP-DAT_resources-empty3.png](../minh-chung/CLEANUP-DAT_resources-empty3.png), [BUDGET-DAT_learner-lab-final.png](../minh-chung/BUDGET-DAT_learner-lab-final.png).
