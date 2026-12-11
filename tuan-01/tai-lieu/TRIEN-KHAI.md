# Hồ sơ triển khai và kiểm chứng hạ tầng tuần 1

[Trang chủ tuần 1](../README.md) · [Kế hoạch tuần 1](KE-HOACH.md) · [Sơ đồ kiến trúc (PNG)](../kien-truc/KIEN-TRUC.png) · [File gốc draw.io](../kien-truc/KIEN-TRUC.drawio) · [Template CloudFormation](../ha-tang/network.yaml)

## 1. Thông tin phiên chạy thực tế trên AWS Learner Lab

| Hạng mục | Giá trị ghi nhận |
| --- | --- |
| AWS Account ID | `7908-8178-9221` |
| Phiên đăng nhập | `voclabs/user5695493=24110226@student.hcmute.edu.vn` |
| Region | `us-east-1` (United States - N. Virginia) |
| Tên CloudFormation Stack | `basic-chaos-week1-network` |
| Thời điểm khởi tạo | `2026-12-10 17:20:04 UTC+0700` |
| Tham số `AzA` / `AzB` | `us-east-1a` (`use1-az1`) / `us-east-1b` (`use1-az2`) |
| Tham số `TesterCidr` | `58.186.196.253/32` |
| Cặp Tag bắt buộc | `Project=basic-chaos-engineering`, `Owner=24110226-24110195` |
| Trạng thái cuối phiên | Đã xóa stack (`DELETE_COMPLETE`), ngân sách tiêu tốn `Used $0 of $50` |

Khi tạo stack trên Learner Lab, mục `Permissions (IAM role)` ở Bước 3 được để trống để CloudFormation dùng trực tiếp quyền của phiên `voclabs` hiện tại, tránh lỗi chặn `iam:PassRole` hoặc tạo role mới.

## 2. Cấu hình mạng và chuỗi Security Group đã triển khai

VPC `10.42.0.0/16` bật cả `EnableDnsSupport` và `EnableDnsHostnames`. Mỗi subnet `/24` có `251` địa chỉ IPv4 khả dụng (AWS giữ 5 địa chỉ đầu/cuối cho định tuyến và DNS nội bộ).

| Subnet | AZ | CIDR | Tự cấp IPv4 public | Bảng định tuyến |
| --- | --- | --- | --- | --- |
| `PublicA` | `us-east-1a` | `10.42.1.0/24` | Có | `PublicRoutes`: `10.42.0.0/16 -> local`, `0.0.0.0/0 -> InternetGateway` |
| `PublicB` | `us-east-1b` | `10.42.2.0/24` | Có | `PublicRoutes`: `10.42.0.0/16 -> local`, `0.0.0.0/0 -> InternetGateway` |
| `DbA` | `us-east-1a` | `10.42.11.0/24` | Không | `PrivateRoutes`: chỉ có `10.42.0.0/16 -> local` |
| `DbB` | `us-east-1b` | `10.42.12.0/24` | Không | `PrivateRoutes`: chỉ có `10.42.0.0/16 -> local` |

Trước khi chạy thật, nhóm đã rà soát [network.yaml](../ha-tang/network.yaml) và bổ sung đầy đủ các rule outbound thiết yếu trên `AppSecurityGroup`. Nếu chỉ mở mỗi `TCP 443` và `TCP 5432`, máy ảo EC2 ở tuần 2 sẽ gặp lỗi phân giải tên miền DNS, lệch đồng hồ ký gói tin AWS API hoặc không tải được gói cài đặt HTTP từ repo hệ điều hành.

| Security Group | Inbound cho phép | Outbound cho phép |
| --- | --- | --- |
| `AlbSecurityGroup` | `TCP 80` từ `TesterCidr` (`58.186.196.253/32`) | `TCP 8080` tới `AppSecurityGroup` |
| `AppSecurityGroup` | `TCP 8080` từ `AlbSecurityGroup` (đóng SSH `22`) | `UDP/TCP 53` (DNS), `TCP 80` (HTTP repo), `TCP 443` (HTTPS cho SSM Agent, S3, pip), `UDP 123` (NTP đồng bộ giờ), `TCP 5432` tới `DbSecurityGroup` |
| `DbSecurityGroup` | `TCP 5432` chỉ từ `AppSecurityGroup` | Rule mặc định của AWS (bị chặn ra ngoài ở tầng mạng do `PrivateRoutes` không có đường ra Internet) |

## 3. Kết quả Outputs thực tế từ phiên chạy ngày 10/12/2026

Các mã Physical ID dưới đây được sinh ra trong phiên kiểm thử ngày `10/12/2026` (khi dựng lại stack ở đầu phiên tuần 2, nhóm sẽ lấy bộ ID mới từ tab `Outputs`):

| Khóa Output / Tài nguyên | Giá trị thực tế trên AWS (`us-east-1`) |
| --- | --- |
| `VpcId` | `vpc-04b77bfe0da7560ba` |
| `PublicSubnetAId` (`us-east-1a`) | `subnet-07db25770129c62b9` |
| `PublicSubnetBId` (`us-east-1b`) | `subnet-018591a05707b91dd` |
| `DbSubnetAId` (`us-east-1a`) | `subnet-0b18fd875bfc9545b` |
| `DbSubnetBId` (`us-east-1b`) | `subnet-0f2dd890e52e831d4` |
| `AlbSecurityGroupId` | `sg-08d8ae3e76f7e4b02` |
| `AppSecurityGroupId` | `sg-02b5b4030ac198402` |
| `DbSecurityGroupId` | `sg-0eb18c6f709649620` |
| `DbSubnetGroupName` | `basic-chaos-week1-network-dbsubnetgroup-4j8rvb2yojln` |
| `InternetGatewayId` | `igw-07d289783495774f8` |
| `PublicRouteTableId` | `rtb-046589ce3542bc3ed` |
| `DbRouteTableId` | `rtb-0dbc5716f1bf2e874` |

## 4. Bảng kiểm tra quyền hạn Learner Lab và lưu ý quan trọng cho tuần 2

Nhóm đã kiểm tra trực tiếp trên Console các dịch vụ sẽ dùng từ tuần 1 đến tuần 3 để phát hiện sớm giới hạn của phiên `voclabs`:

| Dịch vụ | Thao tác đã kiểm tra | Role / Quyền sử dụng | Kết quả | Ghi chú kỹ thuật cho tuần 2–3 |
| --- | --- | --- | --- | --- |
| CloudFormation | Upload `network.yaml` lên S3 tạm, tạo và xóa stack 18 tài nguyên | Quyền phiên `voclabs` (để trống IAM role của stack) | Cho phép | Stack chạy `CREATE_COMPLETE` sau ~50 giây và `DELETE_COMPLETE` sạch sẽ. |
| VPC / EC2 Network | Tạo VPC, 4 Subnet, 2 Route Table, IGW, 3 SG và gắn tag `Project`, `Owner` | Quyền phiên `voclabs` | Cho phép | Mục phụ *Route 53 Resolver DNS Firewall rule groups* báo `Failed to load rule groups` do Lab chặn quyền đọc DNS Firewall, không ảnh hưởng VPC. |
| RDS Subnet Group | Tạo `AWS::RDS::DBSubnetGroup` trên 2 AZ (`DbA`, `DbB`) kèm tag | Quyền phiên `voclabs` | Cho phép | Hiển thị đủ 2 subnet private thuộc `us-east-1a` và `us-east-1b`. |
| RDS PostgreSQL | Mở cấu hình `Standard create` -> `PostgreSQL` -> `Multi-AZ DB instance` | Quyền phiên `voclabs` | Cho phép (cần chỉnh 2 mục mặc định) | Phải đổi từ `db.m7g.large` / `200 GiB` mặc định xuống `Burstable` (`db.t3.micro` hoặc `db.t4g.micro`) và `20 GiB gp3` (trần Lab là `100 GB`), chọn mật khẩu `Self managed`, và **bắt buộc bỏ tích `Enable Enhanced monitoring`** vì tùy chọn này tự tạo IAM role `rds-monitoring-role` (bị Learner Lab cấm). |
| EC2 Instance | Cấu hình `Launch an instance` (`Amazon Linux 2023`, `t3.micro`, `8 GiB`) | `LabInstanceProfile` (`arn:aws:iam::790881789221:instance-profile/LabInstanceProfile`) | Cho phép | Chọn sẵn `LabInstanceProfile` ở mục *Advanced details* để EC2 kết nối được SSM Agent. |
| AWS Lambda | Mở tạo hàm mới và chọn `Custom execution role` | `LabRole` | Cho phép | Không để chế độ tự tạo execution role mới của Lambda; luôn bật *Custom execution role* và chọn `LabRole`. |
| Systems Manager | Truy cập `Run Command` và duyệt danh sách Command document | Quyền phiên `voclabs` | Cho phép | Đọc được danh sách tài liệu lệnh của Amazon để chạy `AWS-RunShellScript` ở tuần 2–3. |

## 5. Minh chứng triển khai, cách ly mạng và dọn tài nguyên

### 5.1. CloudFormation `CREATE_COMPLETE` và `Outputs`

![CloudFormation CREATE_COMPLETE](../minh-chung/01-cfn-create-complete.png)

![CloudFormation Outputs phần đầu](../minh-chung/02a-cfn-outputs-top.png)

![CloudFormation Outputs phần cuối](../minh-chung/02b-cfn-outputs-bottom.png)

### 5.2. VPC (`10.42.0.0/16`), Tags và 4 Subnets trên 2 Availability Zones

![Chi tiết VPC và CIDR](../minh-chung/03a-vpc-details-cidr.png)

![Tags Project và Owner trên VPC](../minh-chung/03b-vpc-tags.png)

![Danh sách Subnets trong tài khoản](../minh-chung/04a-subnets-account-context.png)

![4 Subnets với CIDR và 2 AZ](../minh-chung/04b-subnets-cidr-az.png)

### 5.3. Cách ly bảng định tuyến Public và Private DB

Bảng `public-rt` định tuyến `0.0.0.0/0` qua `igw-07d289783495774f8`, trong khi bảng `db-rt` chỉ giữ route nội bộ `10.42.0.0/16 -> local`:

![Public Route Table](../minh-chung/05-public-route-table.png)

![DB Private Route Table](../minh-chung/06-db-private-route-table.png)

### 5.4. Chuỗi 3 Security Groups (`ALB -> App -> DB`)

- `AlbSecurityGroup` (`sg-08d8ae3e76f7e4b02`): Inbound `TCP 80` từ `58.186.196.253/32`, Outbound `TCP 8080` sang `AppSecurityGroup`.

![ALB SG Inbound](../minh-chung/07a-alb-sg-inbound.png)

![ALB SG Outbound](../minh-chung/07b-alb-sg-outbound.png)

- `AppSecurityGroup` (`sg-02b5b4030ac198402`): Inbound `TCP 8080` từ `AlbSecurityGroup`, Outbound 6 rules (`53 UDP/TCP`, `80`, `443`, `123 UDP`, `5432` sang `DbSecurityGroup`).

![App SG Inbound](../minh-chung/08a-app-sg-inbound.png)

![App SG Outbound](../minh-chung/08b-app-sg-outbound.png)

- `DbSecurityGroup` (`sg-0eb18c6f709649620`): Inbound chỉ nhận `TCP 5432` từ `AppSecurityGroup`.

![DB SG Inbound](../minh-chung/09-db-sg-inbound.png)

### 5.5. RDS DB Subnet Group, cấu hình Multi-AZ và kiểm tra quyền `LabInstanceProfile` / `LabRole` / `SSM`

![RDS DB Subnet Group và Tags](../minh-chung/10-rds-db-subnet-group-tags.png)

![EC2 gắn LabInstanceProfile](../minh-chung/11a-ec2-lab-instance-profile.png)

![Lambda gắn LabRole](../minh-chung/11b-lambda-labrole.png)

![Systems Manager Run Command](../minh-chung/11c-ssm-run-command.png)

![Cấu hình RDS PostgreSQL Multi-AZ trên Learner Lab](../minh-chung/11d-rds-multi-az-preview.png)

### 5.6. Dọn sạch tài nguyên cuối phiên (`DELETE_COMPLETE`)

Cuối phiên ngày `10/12/2026`, nhóm đã xóa stack `basic-chaos-week1-network` để không để sót tài nguyên qua đêm. Toàn bộ tài nguyên tuần 1 thuộc nhóm miễn phí nên ngân sách Vocareum giữ nguyên ở mức `Used $0 of $50`.

![CloudFormation DELETE_COMPLETE](../minh-chung/12-cfn-delete-complete.png)
