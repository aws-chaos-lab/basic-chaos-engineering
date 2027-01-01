# Báo cáo Tổng kết Đề tài — Basic Chaos Engineering trên AWS Learner Lab

- **Môn học:** Cloud Computing đợt 2, HK1 2026–2027 · **Nhóm:** Advanced
- **GVHD:** Huỳnh Xuân Phụng
- **Nhóm thực hiện (`Owner: 24110226-24110195`):**
  - **Phạm Quốc Huy** — MSSV: `24110226`
  - **Phan Tiến Đạt** — MSSV: `24110195`
- **Kho lưu trữ Git:** https://github.com/aws-chaos-lab/basic-chaos-engineering
- **Video demo (≤ 10 phút):** https://drive.google.com/file/d/1eZzMuVLFBLFjA-NKRzRcZ0Hgq4LnOn2i/view?usp=drive_link (`6 phút 20 giây` — xem kịch bản tại [../demo/KICH-BAN-VIDEO.md](../demo/KICH-BAN-VIDEO.md))

---

## 1. Mục tiêu và Phạm vi

Đề tài xây dựng hệ thống web đăng ký vé sự kiện **Végo (`v1.1.1`)** có tính sẵn sàng cao trên **AWS Learner Lab (`us-east-1`)** gồm **ALB + EC2 Auto Scaling Group (2 AZ) + RDS PostgreSQL Multi-AZ**, đồng thời tự phát triển bộ công cụ tiêm lỗi **5 kịch bản Chaos Engineering (`01–05`)** bằng **AWS Lambda và Systems Manager (SSM)** (không sử dụng AWS FIS) và giám sát trực tiếp qua **CloudWatch Dashboard** nhằm kiểm chứng thực nghiệm khả năng chịu lỗi, thời gian phục hồi và tính toàn vẹn dữ liệu.

## 2. Kiến trúc hệ thống & Ràng buộc AWS Learner Lab

![Kiến trúc hệ thống Basic Chaos Engineering trên AWS Learner Lab](../../tuan-01/kien-truc/KIEN-TRUC.png)

*(Bản nguồn cập nhật thông số Tuần 4 — ALB health check `5s/4s/2`, Végo `v1.1.1`, 5 kịch bản `01–05` + khóa SSM & SHA-256 S3 — lưu tại [KIEN-TRUC-TUAN-4.drawio](KIEN-TRUC-TUAN-4.drawio).)*

### 2.1 Thành phần chính (IaC 1-click [../ha-tang/full-stack.yaml](../ha-tang/full-stack.yaml))
- **Mạng (`VPC 10.42.0.0/16`, 2 AZ `us-east-1a`/`us-east-1b`):** 2 Public Subnet cho ALB & EC2 (đóng hoàn toàn SSH cổng `22`, quản trị qua SSM Agent để không phát sinh chi phí NAT Gateway) và 2 Private Subnet cách ly cho RDS Multi-AZ.
- **Bảo mật 3 tầng Security Group & Hardening:** `alb-sg` (chỉ mở HTTP `80` từ `TesterCidr /32`) → `app-sg` (chỉ nhận `8080` từ `alb-sg`) → `db-sg` (chỉ nhận `5432` từ `app-sg`); bắt buộc **IMDSv2**, `PGSSLMODE=verify-full`, bí mật lưu tại SSM Parameter Store (`SecureString`), xác minh **SHA-256** gói `web.tar.gz` tải từ S3 trước khi giải nén dưới quyền root.
- **Tầng ứng dụng & cân bằng tải:** ALB + Target Group (Tuần 4 tối ưu health check `5s` interval / `4s` timeout / `2` threshold) + Launch Template (`AL2023`, `t3.micro`, `8 GiB gp3`, `LabInstanceProfile`) + ASG `2/2/3` bật sẵn Group Metrics `1Minute`.
- **Cơ sở dữ liệu:** RDS PostgreSQL Multi-AZ (`db.t4g.micro`, `20 GiB gp3`, `Public: No`, `MonitoringInterval: 0`, `DeletionPolicy: Delete`).
- **Giám sát & Tiêm lỗi:** CloudWatch Dashboard 6 widget (ALB, ASG, EC2, RDS), script đo ngoài `probe_http.py` (`1 req/s` song song `/health` & `/db` xuất CSV), và 5 hàm Lambda Python 3.12 dùng `LabRole` có guardrail (`EXPECTED_ACCOUNT_ID`, tag `Project`/`Owner`, kiểm tra target khỏe trên ALB, khóa SSM chống chồng chéo, hỗ trợ `dry_run` và rollback).

### 2.2 Tuân thủ ràng buộc Learner Lab
- Chỉ dùng vùng `us-east-1`, dùng sẵn `LabRole` & `LabInstanceProfile` (không tạo IAM user/role), không dùng AWS FIS.
- Cỡ máy `t3.micro` / `db.t4g.micro`, tổng EBS `< 100 GB` (`gp3`), gắn đủ tag `Project=basic-chaos-engineering` và `Owner=24110226-24110195`, dọn sạch tài nguyên cuối mỗi phiên.

## 3. Kết quả 5 thí nghiệm Chaos Engineering (Giả thuyết – Kết quả – Bài học)

*(Điền số liệu đo chính thức Tuần 4 từ [../MAU-KET-QUA.md](../MAU-KET-QUA.md) và so sánh với kết quả chạy thử Tuần 3)*

| ID | Kịch bản | Giả thuyết & Tiêu chí | Tuần 3 (HC `15s`) | Tuần 4 Chính thức (HC `5s`) | Đánh giá & Bài học chính |
| --- | --- | --- | --- | --- | --- |
| 01 | Stop EC2 (`StopInstances`) | `/db ≥ 99%` (5p), ASG `2/2 < 5p` | `/db` `96,39%`, HTTP `39,8s`, ASG `166,8s` | `/db` **`98,45%`** (5p sau lỗi `97,82%`), HTTP **`23,19s`**, ASG **`132,2s`** | **Cải thiện rõ (Đạt ASG `< 5p`):** Hạ HC `15s → 5s` giảm **41,7%** thời gian phục hồi `/db` (`39,8s → 23,19s`), ASG thay máy nhanh hơn `34,6s`. |
| 02 | SSM Stop App (`event-tickets.service`) | `/db ≥ 99%` (5p), ASG `2/2 < 5p` | `/db` `96,50%`, HTTP `23,3s`, ASG `192,3s` | `/db` **`98,71%`** (sau lỗi `98,18%`, **`0` timeout**), HTTP **`8,04s`**, ASG **`102,0s`** | **Cải thiện vượt trội (Đạt `0` timeout & ASG `< 5p`):** Hạ HC `15s → 5s` giảm **65,5%** thời gian phục hồi `/db` (`23,3s → 8,04s`), ELB đánh lỗi sau `21s`, ASG thay máy nhanh gần gấp đôi Tuần 3. |
| 03 | Mất tầng ứng dụng 1 AZ (`EnterStandby` 2p) | `/db ≥ 99%` (2p), rollback về 2 AZ | `/db` `100,00%` (`0` lỗi), rollback OK | Trong Standby **`100,00%`** (`181/181`, `0` lỗi), toàn phiên **`99,64%`**, rollback 2 AZ OK | **ĐẠT:** `us-east-1a` gánh 100% tải suốt `3p18s` Standby không rớt request; sau `ExitStandby` cân bằng lại 2 AZ. |
| 04 | RDS Multi-AZ `ForceFailover` | `/db` phục hồi `≤ 180s`, giữ vé cũ + idempotency | `/db` `98,00%`, phục hồi `22,2s`, dữ liệu OK | `/db` **`98,94%`**, phục hồi **`30,42s`** (RDS Event `34s`), `/health` `99,90%`, dữ liệu & idempotency OK | **ĐẠT:** Sau failover đạt `958/958` (`100%`), tách biệt `/health` giúp ALB giữ đủ 2 target khỏe. |
| 05 | SSM `slow-db.json` (TTL `120s`) | `/db` lỗi kiểm soát, `/health` khỏe, p95 phục hồi | `/db` `27` lỗi `503` (p95 `2.067ms`), hồi phục `116,87s`, `/health` `0` 5xx | Trong lỗi: `31` lỗi `503` trên 1 EC2 (p95 `2.102ms`), hồi phục **`121,58s`**, rollback SSM OK, `/health` **`100%` (`0` 5xx)** | **ĐẠT:** Cô lập lỗi `sqlstate=57014` trên 1 EC2, tự hồi phục sát TTL `120s` và xóa sạch bằng rollback chủ động. |

### 3.1 Phân tích & Giới hạn thí nghiệm
- **Hiệu quả tối ưu ALB Health Check (`15s → 5s`):** Thực nghiệm Tuần 4 chứng minh việc hạ `HealthCheckIntervalSeconds` từ `15s → 5s` (`Timeout = 4s`, `UnhealthyThresholdCount = 2`) rút ngắn đáng kể cửa sổ lỗi: ở **KB 01** thời gian phục hồi `/db` giảm **41,7%** (`39,8s → 23,19s`), ở **KB 02** giảm **65,5%** (`23,3s → 8,04s`, `0` timeout) và ASG thay máy chỉ còn `102,0s–132,2s`. Trade-off thực tế ghi nhận được: khi `End Lab → Start Lab` lại trên Learner Lab, các EC2 cũ đã qua `HealthCheckGracePeriod` (`300s`) sẽ nhanh chóng bị ASG thay bằng cặp EC2 mới khỏe mạnh.
- **Thiết kế tách biệt `/health` và `/db`:** Xác nhận trong Kịch bản `04–05` rằng `/health` chỉ kiểm tra tiến trình ứng dụng, giúp ALB không đánh `Unhealthy` hàng loạt khi DB gặp sự cố hoặc chậm cục bộ.
- **Giới hạn kỹ thuật:**
  1. Kịch bản 03 dùng ASG `EnterStandby` chỉ mô phỏng **mất tầng ứng dụng ở 1 AZ** (có rút tải êm qua deregistration delay), không mô phỏng mất điện/mạng đột ngột toàn bộ AZ vật lý hay sự cố đồng thời tới RDS Primary.
  2. Do AWS Learner Lab không cấp tên miền/ACM để cấu hình HTTPS trên ALB, phiên demo chạy HTTP cổng `80` giới hạn theo `TesterCidr /32` và chỉ sử dụng tài khoản/dữ liệu giả lập.

## 4. Kiểm kê chi phí cuối đợt & Dọn tài nguyên

- **Tổng chi phí thực tế (cả 4 tuần, 2 tài khoản Learner Lab):** **`$0.60 / $100`** (`0.6%` hạn mức), gồm:
  - **Phạm Quốc Huy (`7908-8178-9221`):** `Used $0.3 of $50` (ghi nhận lúc `01/01/2027 12:37 UTC+7` sau khi xóa stack `basic-chaos-week4` bằng Express mode & `End Lab`, ảnh [BUDGET-HUY_learner-lab-final.png](../minh-chung/BUDGET-HUY_learner-lab-final.png)).
  - **Phan Tiến Đạt (`4310-7462-2277`):** `Used $0.3 of $50` (ghi nhận lúc `01/01/2027 00:20 UTC+7` sau khi dọn sạch `DELETE_COMPLETE`, ảnh [BUDGET-DAT_learner-lab-final.png](../minh-chung/BUDGET-DAT_learner-lab-final.png)).
- **Tối ưu chi phí đã áp dụng:** Không dùng NAT Gateway (`$0.045/giờ`), tắt RDS Enhanced Monitoring (`MonitoringInterval: 0`), dùng `Database Insights Standard`, `DeletionPolicy: Delete` tránh lưu snapshot tồn đọng, và xóa toàn bộ stack cuối mỗi phiên.
- **Minh chứng dọn lab:** `tuan-04/minh-chung/` (CloudFormation `DELETE_COMPLETE`, EC2/EBS/EIP/RDS/ALB trống hoàn toàn).

## 5. Phụ lục: Công khai phần có AI hỗ trợ

Công cụ AI sử dụng xuyên suốt 4 tuần: **Antigravity (model `Neon`)** (kèm vòng kiểm duyệt chỉ đọc độc lập `qa-pentest-gate` bằng Codex). Mọi tài nguyên đều được nhóm tự triển khai, chạy thật và kiểm chứng trên AWS Learner Lab; nhóm hiểu và giải thích được toàn bộ cấu hình và mã nguồn.

| Tuần | Phần AI hỗ trợ | Phần nhóm tự thực hiện, chỉnh sửa và kiểm chứng |
| --- | --- | --- |
| **Tuần 1** | Giải thích mô hình Public EC2 đóng SSH 22 thay NAT Gateway; sinh bản nháp `network.yaml` và checklist kiểm quyền. | Tự vẽ sơ đồ AWS Architecture Icons chuẩn trên `draw.io`; sửa lỗi thiếu outbound DNS `53`/HTTP `80`/NTP `123` trong `network.yaml`; chạy thật `basic-chaos-week1-network` (`CREATE_COMPLETE`), tự kiểm quyền `LabRole`/`LabInstanceProfile`/RDS/SSM, lưu 20 ảnh và dọn sạch (`$0/$50`). |
| **Tuần 2** | Sinh khung web Végo `v1.0.0` (Flask/PostgreSQL), `user-data.sh`, `lambda_check_targets.py` và hỗ trợ gỡ lỗi `cloud-init`/timeout. | Tự chạy bộ test PostgreSQL & kiểm thử Chromium; phát hiện và sửa lỗi thiếu biến user-data (Launch Template v2), chuyển RDS Database Insights về `Standard`, tăng Lambda timeout `3s → 15s`; chạy thật ALB/ASG/RDS Multi-AZ/SSM `init-db`, test terminate EC2 tự phục hồi, lưu 19 minh chứng và dọn sạch (`$0/$50`). |
| **Tuần 3** | Hỗ trợ nâng cấp Végo `v1.1.1` (đăng nhập/SSM `secret-key`, Sandbox QR, auto-retry, hook `slow-db.json`), gộp `full-stack.yaml`, viết Dashboard 6 widget, `probe_http.py`, 5 hàm Lambda `01–05`, unit test và rà soát QA/bảo mật. | Chạy `20/20` test web & `15/15` test Tuần 3; Huy siết regex tham số `full-stack.yaml`, Đạt sửa 3 lỗi mức `HIGH` QA ở KB `04–05`; cả hai tự chạy thật trên 2 phiên Learner Lab đủ Baseline 5p + cả 5 kịch bản `01–05`, thu 12 CSV/log + 19 ảnh, dọn sạch (`$0.1/$50`) và rút ra đề xuất hạ health check `15s → 5s`. |
| **Tuần 4** | Hỗ trợ tạo `tuan-04/ha-tang/full-stack.yaml` (health check `5s/4s/2`, xác minh SHA-256 gói S3), công cụ `live_probe_ui.py` + `mo-live-monitor.bat`, kiểm duyệt QA độc lập (`VERDICT: PASS`), cắt ghép video thô bằng `ffmpeg-skill`, phân tích CSV và tổng hợp báo cáo. | Nhóm tự triển khai stack `basic-chaos-week4` trên 2 phiên Learner Lab (`7908-8178-9221` & `4310-7462-2277`), xử lý lỗi S3 bucket & `init-db`, chạy chính thức trọn bộ 5 kịch bản `01–05` (Huy: `01–03`, Đạt: `04–05`), xác minh RDS Events/vé/log `journalctl`, quay 4 clip live AWS Console & upload video demo `6m20s` lên Google Drive, dọn sạch tài nguyên và chốt tổng chi phí `$0.60 / $100`. |
