# La bàn dự án: Đề bài và định hướng

Tài liệu này là bản dịch đề bài gốc, dùng làm mốc đối chiếu để nhóm không lệch hướng. Khi cần quyết định, đối chiếu với tài liệu này trước.

## Thông tin chung

| Mục | Nội dung |
| --- | --- |
| Đề tài | Basic Chaos Engineering: kiểm chứng khả năng chịu lỗi (Nhóm: Advanced) |
| Môn học | Cloud Computing đợt 2, HK1 2026–2027 |
| GVHD | Huỳnh Xuân Phụng |
| Trạng thái | Đang thực hiện |

## Mục tiêu cốt lõi

Chạy các thí nghiệm hỗn loạn có kiểm soát (dừng instance, mô phỏng sự cố AZ, làm chậm cơ sở dữ liệu) để kiểm chứng tính sẵn sàng của hệ thống.

## Sản phẩm dự kiến

- Hệ thống gồm ALB + ASG + RDS Multi-AZ.
- Ít nhất 5 thí nghiệm, tiêm lỗi bằng script Lambda/SSM.
- Ghi nhận theo mẫu: giả thuyết, kết quả, bài học rút ra.
- Một CloudWatch dashboard theo dõi trong suốt quá trình thí nghiệm.

## Yêu cầu kỹ thuật cụ thể

- Dịch vụ sử dụng: EC2, Auto Scaling, ELB, RDS, Systems Manager, Lambda, CloudWatch.
- **Không dùng AWS FIS** (không nằm trong danh sách được phép). Tự viết script tiêm lỗi.

## Kế hoạch 4 tuần

Mỗi sinh viên làm tối thiểu 8 giờ mỗi tuần.

| Tuần | Nội dung theo đề bài | Kế hoạch chi tiết |
| --- | --- | --- |
| 1 | Tìm hiểu dịch vụ, thiết kế kiến trúc, vẽ sơ đồ, dựng nền tảng (VPC/IAM LabRole/S3...) và gắn tag | [tuan-01](tuan-01/) |
| 2 | Triển khai các chức năng cốt lõi trên AWS và kiểm thử từng thành phần | [tuan-02](tuan-02/) |
| 3 | Tích hợp, bảo mật, giám sát (CloudWatch), tự động hóa/IaC nếu phù hợp | [tuan-03](tuan-03/) |
| 4 | Kiểm thử tổng thể, tối ưu chi phí, dọn tài nguyên, viết báo cáo và demo | [tuan-04](tuan-04/) |

## Yêu cầu chung

- Nhóm tối đa 2 sinh viên, hoàn thành trong 4 tuần.
- Nộp worklog mỗi tuần, ghi vai trò và số giờ của từng sinh viên. Mẫu: [WORKLOG.md](WORKLOG.md).
- Được dùng LLM/AI (ChatGPT, Claude, Amazon Q Developer...) để tham khảo, sinh code và gỡ lỗi. Điều kiện:
  - Mọi tài nguyên phải được triển khai và chạy thật trên AWS Learner Lab.
  - Nêu rõ phần nào có AI hỗ trợ.
  - Sinh viên phải giải thích được mọi cấu hình và đoạn code khi vấn đáp.

## Ràng buộc AWS Learner Lab

- Chỉ dùng region `us-east-1` hoặc `us-west-2`.
- Dùng `LabRole` và `LabInstanceProfile`. Không tạo IAM user hoặc role.
- EC2 chỉ từ cỡ nano đến large. Tối đa 9 instance và 32 vCPU chạy đồng thời mỗi region.
- EBS tối đa 100 GB, loại gp2 hoặc gp3.
- Gắn tag `Project` và `Owner` cho tài nguyên.
- Dừng hoặc xóa tài nguyên sau mỗi phiên làm việc.
- Báo cáo chi phí cuối đợt.

## Minh chứng cần nộp

- Ảnh chụp Console/CLI, thể hiện Account ID, Region và thời gian.
- Mã nguồn và template trên Git.
- Báo cáo và sơ đồ kiến trúc.
- Video demo tối đa 10 phút.

## Checklist giữ nhịp

Trước mỗi phiên lab:

- [ ] Đang dùng đúng region (`us-east-1`).
- [ ] Tài nguyên mới đều có tag `Project` và `Owner`.
- [ ] Không tạo IAM user/role, không dùng AWS FIS.
- [ ] Không có credentials, session token hay mật khẩu trong file chuẩn bị commit.

Sau mỗi phiên lab:

- [ ] Chụp ảnh minh chứng có Account ID, Region và thời gian.
- [ ] Lưu cấu hình, log, kết quả vào Git.
- [ ] Cập nhật worklog (giờ làm, phần AI hỗ trợ).
- [ ] Dừng hoặc xóa tài nguyên còn tính phí, ghi lại chi phí.

Khi làm thí nghiệm (tuần 3 và 4):

- [ ] Có ít nhất 5 thí nghiệm, mỗi thí nghiệm có giả thuyết, kết quả, bài học.
- [ ] Dashboard CloudWatch đang mở và ghi lại trong lúc chạy.
- [ ] Script tiêm lỗi chạy qua Lambda hoặc SSM.
