# Kịch bản Video Demo Cuối Đợt (~9 phút, tối đa 10 phút)

- **Người quay chính:** Phan Tiến Đạt (`24110195`) · **Phối hợp chuẩn bị số liệu/sơ đồ:** Phạm Quốc Huy (`24110226`)
- **Độ dài mục tiêu:** `8:30 – 9:30` (bắt buộc `≤ 10:00` theo đề bài).
- **Công cụ:** OBS Studio hoặc Xbox Game Bar (`1080p`, `30fps`, rõ chữ trên Console & terminal).

## Checklist bảo mật & kỹ thuật trước khi bấm quay

- [ ] **Không để lộ** AWS Access Key, Secret Key, Session Token, mật khẩu DB, `secret-key` SSM hoặc nội dung terminal `aws configure`.
- [ ] Phóng to chữ trình duyệt/terminal (`110%–125%`) để người xem đọc được Account ID, Region (`us-east-1`), biểu đồ CloudWatch và dòng log CSV.
- [ ] Mở sẵn các tab theo đúng thứ tự trình bày: Sơ đồ kiến trúc → AWS Console (`us-east-1`: CloudFormation Outputs, ALB/Target Group, ASG, RDS Multi-AZ, CloudWatch Dashboard, Lambda) → Web Végo → **Live Probe Monitor** (`http://127.0.0.1:8765`, nhấp đúp [mo-live-monitor.bat](mo-live-monitor.bat) để tự bật song song `probe_http.py` và giao diện live) → Bảng tổng hợp `MAU-KET-QUA.md` → Ngân sách Learner Lab.
- [ ] Dùng **tài khoản & dữ liệu giả lập** khi thao tác trên web Végo (HTTP demo giới hạn `/32`).

## Phân bổ 5 phân đoạn (~9 phút)

| Thời lượng | Màn hình hiển thị | Nội dung thuyết minh chính |
| --- | --- | --- |
| **0:00 – 1:00** *(1 phút)* | Sơ đồ kiến trúc (`KIEN-TRUC.png` / bản cập nhật Tuần 4) + trang chủ AWS Console (thấy Account ID & Region `us-east-1`) | Giới thiệu đề tài *Basic Chaos Engineering: kiểm chứng khả năng chịu lỗi* (Nhóm Advanced — Huy `24110226` & Đạt `24110195`). Nêu mục tiêu kiểm chứng tính sẵn sàng bằng 5 kịch bản tự viết qua Lambda/SSM (không dùng AWS FIS), chạy trên AWS Learner Lab `us-east-1` với kiến trúc 2 AZ, 3 tầng Security Group và không dùng NAT Gateway để tối ưu chi phí. |
| **1:00 – 2:30** *(1.5 phút)* | CloudFormation `basic-chaos-week4` (`CREATE_COMPLETE`) → Target Group (`2/2 Healthy`, health check `5s/4s/2`) → ASG (`2/2/3`, Group Metrics) → RDS Multi-AZ (`Available`, private) → CloudWatch Dashboard 6 widget | Cho thấy hạ tầng dựng 1-click bằng IaC kèm xác minh SHA-256 gói S3 và IMDSv2. Chỉ rõ web Végo `v1.1.1` chạy qua ALB xoay vòng 2 AZ (`X-App-Instance`), DB PostgreSQL Multi-AZ nằm ở subnet private, và CloudWatch Dashboard theo dõi đồng thời ALB, ASG, EC2 và RDS ở trạng thái baseline ổn định. |
| **2:30 – 5:30** *(3 phút)* | Split-screen hoặc chuyển nhanh giữa: Terminal chạy `probe_http.py` → AWS Lambda Console (`dry_run: true` rồi `dry_run: false`) → CloudWatch Dashboard + ASG/Target Group | **Demo trực tiếp 1 kịch bản thật** *(khuyến nghị Kịch bản 01 Stop EC2 hoặc Kịch bản 02 SSM Stop App để thấy rõ hiệu quả tối ưu health check `5s` và cơ chế tự phục hồi ASG; hoặc Kịch bản 03 AZ Standby nếu cần ngắn gọn)*: giải thích guardrail an toàn (`EXPECTED_ACCOUNT_ID`, tag `Project`/`Owner`, kiểm tra target khỏe, khóa SSM), bấm tiêm lỗi, chỉ rõ thời điểm lỗi xuất hiện trên `probe_http.py`, ALB rút tải sang AZ còn lại, ASG thay máy mới và xác nhận hệ thống phục hồi hoàn toàn. |
| **5:30 – 8:00** *(2.5 phút)* | Bảng tổng hợp 5 kịch bản trong `tuan-04/MAU-KET-QUA.md` + lướt nhanh ảnh CloudWatch Dashboard `EXP-01` → `EXP-05` | Điểm qua kết quả đo thực tế của **cả 5 kịch bản (`01–05`)**: so sánh trước/sau khi hạ ALB health check `15s → 5s` ở KB `01–02`, độ sẵn sàng `~100%` ở KB `03` (nêu rõ giới hạn mô phỏng mất AZ tầng ứng dụng), phục hồi kết nối + bảo toàn dữ liệu & idempotency ở KB `04` (RDS Multi-AZ ForceFailover), và cô lập lỗi `/db` `503` mà không làm sập `/health` ở KB `05` (`slow-db.json` TTL `120s`). |
| **8:00 – 9:00** *(1 phút)* | Ảnh/màn hình `DELETE_COMPLETE`, kiểm kê EC2/RDS/ALB trống, ngân sách Learner Lab (`Used $X of $50`) + mục AI trong báo cáo | Trình bày chi phí cuối đợt (sát `$0` nhờ dọn sạch cuối mỗi phiên và không dùng NAT Gateway/Enhanced Monitoring), thứ tự dọn lab an toàn (ASG trước → ALB/TG → RDS không final snapshot → VPC), và công khai minh bạch các phần có AI hỗ trợ kèm phần nhóm tự triển khai/kiểm chứng trên AWS Learner Lab. |

## Liên kết video sau khi quay

- **Link video (Google Drive / YouTube Unlisted):** https://drive.google.com/file/d/1eZzMuVLFBLFjA-NKRzRcZ0Hgq4LnOn2i/view?usp=drive_link *(file `basic-chaos-tuan-04-demo.mp4` — bản ghép thực nghiệm live AWS + Web Végo + CloudWatch Dashboard + Tiêm lỗi/Tự hồi phục/Rollback KB05)*
- **Thời lượng thực tế:** `6 phút 20 giây` (`379.8s`, đạt giới hạn `≤ 10:00`)
- **Ngày quay / dựng:** `31/12/2026 – 01/01/2027`
