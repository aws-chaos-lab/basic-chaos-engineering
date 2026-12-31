# Kết quả chạy thử Tuần 3 — Phan Tiến Đạt (`24110195`)

- **Ngày thực hiện:** `24/12/2026` · **Vùng:** `us-east-1` · **Account ID:** `431074622277`
- **Hạ tầng triển khai:** 1-Click CloudFormation [full-stack.yaml](../ha-tang/full-stack.yaml) (stack `basic-chaos-week3`, VPC `vpc-0545be789edcfc0d3`), gói Végo `v1.1.1` (`s3://basic-chaos-vego-24110195/event-tickets/v1.1.1/web-week3.tar.gz`), ALB `basic-chaos-alb`, TG `basic-chaos-tg`, ASG `basic-chaos-asg` (`2/2/3`, ELB health check, Group Metrics `1Minute`), RDS PostgreSQL Multi-AZ private `basic-chaos-pg`.
- **Kiểm tra đầu phiên:** `init-db` thành công qua SSM Run Command, `GET /health` & `GET /db` qua ALB trả `200 OK`, Lambda `basic-chaos-check-targets` trả `"ready": true` (2 EC2 `Online`/`Healthy` ở `us-east-1a` & `us-east-1b`: `ip-10-42-1-44.ec2.internal` và `ip-10-42-2-233.ec2.internal`; RDS `multi_az: true`, `publicly_accessible: false`), CloudWatch Dashboard `basic-chaos-week3` hiển thị đủ 6 widget.

## Bảng tổng hợp số liệu thực đo (Baseline + Kịch bản 04–05)

| Bài đo | Thời điểm tiêm lỗi (UTC) | `/db` Thành công | `/db` Phục hồi (10x 2xx) | `/db` p50 / p95 | `/health` Thành công | Dữ liệu & Minh chứng |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| **Baseline (5 phút)** | `09:02:03Z – 09:07:02Z` | **97.97%** (`290/296`, `5` 502 + `1` net_err) | `1.0s` | `544.4 / 606.4 ms` | **99.32%** (`294/296`) | [baseline-5m-dat.csv](baseline-5m-dat.csv), [01-dashboard-baseline.png](../minh-chung/01-dashboard-baseline.png) |
| **04 · RDS Multi-AZ `ForceFailover`** | `10:31:18Z` (`run_id: sc04-9a4647c1`, `us-east-1b` → `us-east-1a`) | **98.00%** (`1227/1252`, `22` 5xx + `3` net_err) | **`22.2s`** — **ĐẠT (`≤ 180s`)** | `545.8 / 718.9 ms` | **99.28%** (`1243/1252`) | [sc04-run1.csv](sc04-run1.csv), [sc04-lambda-inject.json](sc04-lambda-inject.json), [05-sc04-rds-failover.png](../minh-chung/05-sc04-rds-failover.png) |
| **05 · SSM `slow-db.json` (`us-east-1b`, `sleep=2s`, `TTL=120s`)** | `10:51:37Z` *(tự hết hạn TTL ~`10:53:37Z`)* | **92.72%** (`382/412`, đúng `27` lỗi `503` + `3` net_err) | **`116.87s`** — **ĐẠT (khớp `TTL 120s`)** | `557.0 / 2067.1 ms` | **99.03%** (`408/412`, **`0` lỗi 5xx**) | [sc05-run1.csv](sc05-run1.csv), [06-sc05-slow-db.png](../minh-chung/06-sc05-slow-db.png) |

## Phân tích chi tiết & Đối chiếu mốc thời gian

### 1. Kịch bản 04 — RDS Multi-AZ `ForceFailover` (`sc04-run1.csv`)
- **Kích hoạt:** Lambda `basic-chaos-04-rds-failover` (`run_id: sc04-9a4647c1`) gọi `RebootDBInstance(ForceFailover=True)` lúc **`2026-12-24T10:31:18Z`** (xác minh cùng VPC `vpc-0545be789edcfc0d3`, khóa SSM `/basic-chaos/locks/basic-chaos-asg`, primary AZ trước failover là `us-east-1b`, standby là `us-east-1a`; chi tiết đầu ra lưu tại [sc04-lambda-inject.json](sc04-lambda-inject.json)).
- **Diễn biến gián đoạn trên `/db`:**
  - `10:31:26.200Z`: `1` lỗi kết nối (`http_status=0`, `3.269ms`) khi kết nối TCP cũ tới RDS Primary bị ngắt.
  - **`10:31:26Z – 10:31:39Z`:** Đợt **`503` ngắn thứ hai** gồm `10` lỗi `503` liên tiếp (`10:31:30Z – 10:31:39Z`) trên cả hai EC2 (`ip-10-42-1-44` và `ip-10-42-2-233`) tương ứng với giai đoạn RDS Multi-AZ chuyển đổi đầu mối DNS sang `us-east-1a` và **hoàn tất tạo máy dự phòng mới**.
  - Từ `10:31:40.200Z` trở đi, `/db` trả chuỗi `200 OK` liên tiếp → thời gian phục hồi đo bằng `probe_http.py --analyze --fault-start-utc 2026-12-24T10:31:18Z` là **`22.2s`** (đạt yêu cầu `≤ 180s`).
  - *(Các lỗi `502` đơn lẻ rải rác sau `10:32Z` không kèm header `app_instance` thuộc nhiễu kết nối từ máy đo đặt tại Việt Nam tới `us-east-1`, tương tự nền `baseline-5m-dat.csv`.)*
- **Tách biệt `/health` & Toàn vẹn dữ liệu:** `/health` giữ mức **99.28%** xoay vòng đều 2 AZ (`633 / 610`), ALB không đánh `Unhealthy` target. Sau khi `action="status"` báo RDS `available` tại `us-east-1a`, kiểm tra trực tiếp trên web Végo xác nhận **tra cứu được mã vé cũ** đặt trước failover và **đặt vé mới** ghi DB bình thường.

### 2. Kịch bản 05 — SSM `slow-db.json` có TTL (`sc05-run1.csv`)
- **Kích hoạt:** Lambda `basic-chaos-05-ssm-slow-db` gửi lệnh SSM ghi nguyên tử `/etc/event-tickets/slow-db.json` (`0640 root:eventtickets`, `sleep_seconds=2`, `ttl_seconds=120`) lúc **`2026-12-24T10:51:37Z`** lên duy nhất EC2 ở `us-east-1b` (`ip-10-42-2-233.ec2.internal`).
- **Diễn biến lỗi & Cô lập tác động:**
  - Từ **`10:51:42.866Z`** đến **`10:53:30.866Z`**, ghi nhận **đúng `27` lỗi HTTP `503`** (`latency ~2.040–2.152 ms` do `pg_sleep(2)` chạm `statement_timeout`, đẩy p95 toàn phiên lên **`2.067,1 ms`**), và **100% số lỗi `503` này chỉ phát sinh trên `ip-10-42-2-233.ec2.internal`**.
  - EC2 còn lại (`ip-10-42-1-44.ec2.internal`, `us-east-1a`) có **`0` lỗi `503`** suốt giai đoạn sự cố.
  - Endpoint `/health` ghi nhận **`0` lỗi `5xx`** (`408/412 = 99.03%`, chỉ có `4` lỗi mạng cục bộ sau `10:56Z` khi sự cố đã kết thúc).
- **Tự hồi phục theo TTL:** Hết hạn TTL `120s` (~`10:53:37Z`), `/db` tự trở lại `200 OK` trên cả 2 EC2 với thời gian phục hồi **`116.87s`** (khớp sát với cấu hình `TTL = 120s`).

### 3. Lưu ý bổ sung sang Tuần 4 (theo góp ý GVHD)
- Ở phiên chạy thử Tuần 3, đầu ra JSON của lệnh `action="status"` (KB04) và đầu ra JSON của Lambda KB05 (`ssm_command_id`, thời điểm ghi/xóa file) được kiểm tra trực tiếp trên Console nhưng chưa xuất thành tệp rời trong Git.
- Trong phiên chạy chính thức **Tuần 4** (`tuan-04/ket-qua/`), toàn bộ đầu ra JSON của Lambda (`exp04-lambda-inject.json`, `exp04-lambda-status.json`, `exp05-lambda-inject.json`, `exp05-lambda-rollback.json`) sẽ được lưu đầy đủ kèm `ssm_command_id`, thời điểm ghi/xóa file và `recent_events` của RDS để đối chiếu trực tiếp.
- **Dọn dẹp cuối phiên Tuần 3:** Đã xóa Dashboard, các hàm Lambda, khóa SSM `/basic-chaos/locks/basic-chaos-asg`, RDS và stack `basic-chaos-week3` (`DELETE_COMPLETE`, xem [07-cfn-delete-complete.png](../minh-chung/07-cfn-delete-complete.png) và [08-learner-lab-budget.png](../minh-chung/08-learner-lab-budget.png)).
