# Home/Office Inference trên GeoLife

> Đoán **nhà** và **công ty** của mỗi người dùng từ dữ liệu GPS không nhãn (GeoLife 1.3, 182 user), rồi phục vụ kết quả qua API trên AWS cho ô tìm kiếm của app gọi xe.

| | |
|---|---|
| **Bài toán** | Gợi ý sẵn "Nhà" và "Công ty" khi người dùng mở ô tìm điểm đến |
| **Model** | 2 version: `heuristic-v1` (gom tham lam) và `dbscan-v2` (DBSCAN), chung bước stay point và bỏ phiếu |
| **Triển khai** | Lambda batch tính trước → S3 → API Gateway + Lambda tra cứu, đăng nhập Cognito |
| **Phát hành** | SageMaker Model Registry (version Approved là model chính) + canary theo user |
| **Giám sát** | CloudWatch dashboard, alarm độ trễ / lỗi / DLQ, 3 alarm drift dữ liệu (PSI) |
| **Hạ tầng** | Toàn bộ bằng Terraform, vùng `ap-southeast-1` (Singapore) |

---

## 1. Toàn cảnh

```mermaid
flowchart LR
    A[("GPS GeoLife<br/>182 user")] --> M["<b>CP1 · Model</b><br/>làm sạch → stay point<br/>→ gom địa điểm → bỏ phiếu"]
    M --> B["<b>CP2 · Lambda batch</b><br/>tính trước mọi user<br/>× 2 version"]
    B -->|ghi| S[("S3 results/")]
    R["<b>CP2 · Registry + canary</b><br/>chọn model cho từng user"] -.-> S
    S -->|đọc| API["<b>CP3 · API tra cứu</b><br/>JWT · ~18 ms"]
    API --> APP["App gọi xe"]
    B -.log.-> CW["<b>CP3 · CloudWatch</b><br/>alarm · drift"]
    API -.log.-> CW
    classDef ml fill:#fbeee6,stroke:#c15f3c,color:#1f1e1d
    classDef run fill:#f6e7df,stroke:#d9a58c,color:#1f1e1d
    classDef store fill:#e5edf6,stroke:#7f9fc6,color:#1f1e1d
    classDef mon fill:#e8eee0,stroke:#8ea474,color:#1f1e1d
    classDef err fill:#fbeaea,stroke:#d99a9a,color:#1f1e1d
    classDef ext fill:#ffffff,stroke:#b9b4a6,color:#1f1e1d
    class A,S store
    class M ml
    class B,R,API run
    class CW mon
    class APP ext
```

---

## 2. Model: từ điểm GPS đến nhà / công ty

```mermaid
flowchart LR
    P0[("Điểm GPS thô")] --> P1
    P1["① Làm sạch<br/><small>bỏ dòng trùng<br/>tốc độ &gt; 300 km/h<br/>outlier ≤ 5 điểm</small>"] --> P2
    P2["② Stay point<br/><small>ở trong 200 m ≥ 30 phút<br/>tính cả lúc máy tắt (gap-stay)</small>"] --> P3
    P3["③ Gom địa điểm<br/><small>v1: quanh stay dài nhất, 200 m<br/>v2: DBSCAN eps 200 m</small>"] --> P4
    P4["④ Bỏ phiếu<br/><small>mỗi đêm 20h–7h: 1 phiếu nhà<br/>mỗi ngày 9h–18h T2–T6: 1 phiếu công ty</small>"] --> P5
    P5["⑤ Confidence<br/><small>bốc lại phiếu 200 lần<br/>cần ≥ 7 phiếu</small>"] --> OUT[("home · office<br/>confidence · cờ")]
    classDef ml fill:#fbeee6,stroke:#c15f3c,color:#1f1e1d
    classDef run fill:#f6e7df,stroke:#d9a58c,color:#1f1e1d
    classDef store fill:#e5edf6,stroke:#7f9fc6,color:#1f1e1d
    classDef mon fill:#e8eee0,stroke:#8ea474,color:#1f1e1d
    classDef err fill:#fbeaea,stroke:#d99a9a,color:#1f1e1d
    classDef ext fill:#ffffff,stroke:#b9b4a6,color:#1f1e1d
    class P0,OUT store
    class P1,P2,P3,P4,P5 ml
```

Hai version chỉ khác **bước ③**. Mọi ngưỡng được chọn trên nhóm validation và ghi lại kèm căn cứ trong [`notes/assumptions.md`](notes/assumptions.md); lý do của từng lựa chọn nằm trong [`notes/decisions.md`](notes/decisions.md).

**Quy trình đánh giá** (không có nhãn nhà / công ty, nên so bằng chỉ số không cần nhãn):

```mermaid
flowchart LR
    S1["Khảo sát<br/>182 user<br/><small>chỉ mô tả</small>"] --> S2["Lọc bản sao<br/>+ chia theo user<br/><small>115 validation / 57 test</small>"]
    S2 --> S3["Chọn ngưỡng<br/><small>chỉ trên validation</small>"]
    S3 --> S4["Test<br/><small>chạy đúng một lần</small>"]
    classDef ml fill:#fbeee6,stroke:#c15f3c,color:#1f1e1d
    classDef run fill:#f6e7df,stroke:#d9a58c,color:#1f1e1d
    classDef store fill:#e5edf6,stroke:#7f9fc6,color:#1f1e1d
    classDef mon fill:#e8eee0,stroke:#8ea474,color:#1f1e1d
    classDef err fill:#fbeaea,stroke:#d99a9a,color:#1f1e1d
    classDef ext fill:#ffffff,stroke:#b9b4a6,color:#1f1e1d
    class S1,S2,S3,S4 ml
```

---

## 3. Kiến trúc trên AWS

```mermaid
flowchart LR
    RB["run_batch.ps1<br/><small>gửi việc từng user</small>"] -->|Event · async| LB["Lambda batch<br/><small>image · 2048 MB</small>"]
    LB -->|ghi| S3[("S3 results/<br/><small>&lt;model&gt;/&lt;user&gt;.json<br/>_default.json = model chính</small>")]
    LB -->|lỗi sau 2 lần thử| DLQ["SQS DLQ"]
    RB -->|sau mỗi đợt| PM["push_metrics<br/><small>PSI drift</small>"]
    REG["SageMaker<br/>Model Registry"] -->|Approve| SYNC["registry-sync<br/><small>EventBridge → Lambda</small>"]
    SYNC -->|ghi _default.json| S3
    APP["App gọi xe<br/><small>ID token Cognito</small>"] -->|sync| GW["API Gateway<br/><small>kiểm JWT</small>"]
    GW --> LK["Lambda tra cứu<br/><small>đọc 1 file · canary</small>"]
    S3 -->|đọc| LK
    LK -.log.-> CW["CloudWatch<br/><small>dashboard · alarm</small>"]
    LB -.log.-> CW
    DLQ -.alarm.-> CW
    PM -.HomeOffice/Drift.-> CW
    classDef ml fill:#fbeee6,stroke:#c15f3c,color:#1f1e1d
    classDef run fill:#f6e7df,stroke:#d9a58c,color:#1f1e1d
    classDef store fill:#e5edf6,stroke:#7f9fc6,color:#1f1e1d
    classDef mon fill:#e8eee0,stroke:#8ea474,color:#1f1e1d
    classDef err fill:#fbeaea,stroke:#d99a9a,color:#1f1e1d
    classDef ext fill:#ffffff,stroke:#b9b4a6,color:#1f1e1d
    class LB,LK,SYNC run
    class S3 store
    class CW,PM mon
    class DLQ err
    class RB,REG,APP,GW ext
```

| Thành phần | Vì sao chọn |
|---|---|
| **Hai Lambda** (batch + tra cứu) | User nặng nhất mất ~72 s, vượt giới hạn 30 s của API Gateway, nên tính trước rồi chỉ đọc kết quả |
| **Batch gọi async** | Không ai đứng chờ; AWS tự thử lại 2 lần, lỗi hẳn vào DLQ |
| **Tra cứu sync** | Chỉ đọc một file JSON trên S3, p50 khoảng 18 ms trong Lambda |
| **Model Registry** | Bấm Approve là đổi model chính, không cần `terraform apply` |
| **Cognito + JWT** | Mỗi người chỉ xem được kết quả của chính mình (`custom:geolife_id`), nhóm `admin` xem được tất cả |

### Một lần tra cứu đi qua những đâu

```mermaid
sequenceDiagram
    autonumber
    participant App as App gọi xe
    participant GW as API Gateway
    participant L as Lambda tra cứu
    participant S3 as S3 results/
    App->>GW: GET /v1/users/{id}/home-office<br/>Authorization: Bearer <ID token>
    GW->>GW: Kiểm JWT (Cognito)
    GW->>L: Chuyển request
    L->>L: Chọn model: băm sha256(salt:user_id) % 100<br/>nhỏ hơn CANARY_PERCENT → model canary
    L->>S3: Đọc results/<model>/<user>.json
    S3-->>L: home, office, confidence
    L-->>App: 200 JSON<br/>X-Model-Version, X-Canary
```

### Đổi model an toàn: registry + canary

```mermaid
flowchart LR
    A["Version mới<br/>đăng ký vào registry"] --> B["Canary 10%<br/><small>canary_percent = 10</small>"]
    B -->|ổn| C["Tăng 50%"]
    C -->|ổn| D["Approve trong registry<br/><small>thành model chính</small>"]
    B -->|lỗi| R["Rollback<br/><small>canary_percent = 0</small>"]
    C -->|lỗi| R
    classDef ml fill:#fbeee6,stroke:#c15f3c,color:#1f1e1d
    classDef run fill:#f6e7df,stroke:#d9a58c,color:#1f1e1d
    classDef store fill:#e5edf6,stroke:#7f9fc6,color:#1f1e1d
    classDef mon fill:#e8eee0,stroke:#8ea474,color:#1f1e1d
    classDef err fill:#fbeaea,stroke:#d99a9a,color:#1f1e1d
    classDef ext fill:#ffffff,stroke:#b9b4a6,color:#1f1e1d
    class A,B,C ext
    class D run
    class R err
```

Băm theo user nên **mỗi người luôn thấy cùng một model** (sticky), tăng phần trăm chỉ thêm người chứ không đổi qua lại. Ở 10% có 19 user dùng `dbscan-v2`.

---

## 4. Giám sát và drift

```mermaid
flowchart LR
    G[("GPS thật trên S3<br/>115 user mốc")] --> F["Tính đặc trưng<br/>theo user-ngày"]
    F --> P["So với mốc<br/>PSI 10 nhóm"]
    P --> M1["Số điểm / ngày<br/><small>alarm &gt; 0,05</small>"]
    P --> M2["% điểm ban đêm<br/><small>alarm &gt; 0,02</small>"]
    F --> M3["% điểm bị lọc<br/><small>alarm &gt; +1,0 điểm %</small>"]
    M1 & M2 & M3 --> CW["CloudWatch<br/>3 alarm drift"]
    classDef ml fill:#fbeee6,stroke:#c15f3c,color:#1f1e1d
    classDef run fill:#f6e7df,stroke:#d9a58c,color:#1f1e1d
    classDef store fill:#e5edf6,stroke:#7f9fc6,color:#1f1e1d
    classDef mon fill:#e8eee0,stroke:#8ea474,color:#1f1e1d
    classDef err fill:#fbeaea,stroke:#d99a9a,color:#1f1e1d
    classDef ext fill:#ffffff,stroke:#b9b4a6,color:#1f1e1d
    class G store
    class F,P ml
    class M1,M2,M3,CW mon
```

- **Ngưỡng lấy từ nhiễu nền**: bốc lại 115 user mốc 500 lần khi không có drift, lấy p95. Ngưỡng 0,25 trong sách quá lỏng với dữ liệu này.
- **Đã thử bằng cách tiêm drift** vào dữ liệu thật: giữ 1/2 điểm → PSI 0,316; lệch +2 giờ → 0,156; nhiễu toạ độ 50 m → % điểm bị lọc +9,5. Dữ liệu gốc: không alarm nào kêu.
- `run_batch.ps1` tự đo và đẩy số đo drift sau mỗi đợt batch không lỗi (bỏ qua bằng `-SkipDrift`).

---

## 5. Cấu trúc thư mục

```
Home_Office/
├── src/                 code pipeline
│   ├── preprocess/      đọc .plt, làm sạch, giờ địa phương
│   ├── stays/           stay point (Li et al. 2008, neo h1_mean)
│   ├── places/          gom địa điểm v1 / v2, bỏ phiếu + confidence
│   ├── drift/           đặc trưng, PSI, tiêm drift, đẩy CloudWatch
│   ├── eda/             hàm phục vụ notebook (chia tập, quét ngưỡng)
│   └── models.py, infer.py, params.py
├── notebooks/
│   ├── survey/          01–04  khảo sát toàn bộ 182 user (chỉ mô tả)
│   ├── tuning/          05–14  chọn ngưỡng, chỉ nhóm validation
│   ├── test/            15     test chạy một lần
│   └── drift/           16     nhiễu nền, ngưỡng và tiêm drift
├── params/              ngưỡng của từng version (heuristic-v1.json, dbscan-v2.json)
├── batch/               Lambda batch: handler, Dockerfile, run_batch.ps1
├── api/                 Lambda tra cứu, openapi.yaml, script thử API / canary
├── registry_sync/       Lambda đồng bộ registry → results/_default.json
├── deploy/              Terraform, upload dữ liệu, registry, Cognito (xem deploy/README.md)
├── demo_ui/             giao diện app gọi xe giả lập để demo API
├── tests/               pytest
├── outputs/             CSV do pipeline ghi ra
├── notes/               assumptions.md (ngưỡng), decisions.md (quyết định)
├── reports/             slide HTML: cp1, cp2, cp3, tong_ket_du_an (← → chuyển slide)
└── data/                dữ liệu thô và trung gian (không commit)
```

---

## 6. Cài đặt và chạy

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt          # thêm requirements-dev.txt để chạy test
```

Tải GeoLife 1.3 và giải nén sao cho có `data/raw/geolife/Data/000/Trajectory/*.plt`. Mọi lệnh chạy từ thư mục gốc.

**Pipeline trên máy**

```powershell
python src/preprocess/check_raw_format.py                       # kiểm tra định dạng .plt
python src/preprocess/convert_raw.py                            # chuyển sang data/interim (một lần, ~10 phút)
python src/eda/split.py                                         # chia validation / test (một lần)
python src/preprocess/clean_trajectory.py --save-clean data/processed/clean
python src/stays/detect.py                                      # stay point
python src/places/cluster_v1.py                                 # gom địa điểm v1
python src/places/cluster_v2.py                                 # gom địa điểm v2
python src/places/home_office_conf.py --version v2              # bỏ phiếu, ghi outputs/home_office_v2_val.csv
python -m pytest tests                                          # test
```

**Trên AWS** (chi tiết từng bước: [`deploy/README.md`](deploy/README.md))

```powershell
.\batch\run_batch.ps1            # tính lại cho 182 user × 2 model, rồi đo drift
.\api\test.ps1                   # gọi thử API
.\api\canary_check.ps1           # đếm user theo từng model khi chạy canary
```

---

## 7. Trạng thái

| Checkpoint | Đã xong |
|---|---|
| **CP1** · dữ liệu và model | Khảo sát, lọc bản sao, chia 115 / 57; làm sạch; stay point; v1 và v2; bỏ phiếu + confidence; test một lần |
| **CP2** · triển khai và phát hành | 2 Lambda, API Gateway, Terraform; Model Registry (v1, v2); canary theo user + rollback; đăng nhập Cognito |
| **CP3** · phục vụ và giám sát | Đo sync / async; dashboard CloudWatch + alarm; 3 alarm drift, ngưỡng từ nhiễu nền, thử bằng tiêm drift; batch tự đo drift |

Hạn chế đã biết: không có nhãn nhà / công ty nên không đo được độ đúng; ngưỡng drift chọn và thử trên cùng 115 user; múi giờ tra theo ô 0,5° (xấp xỉ).
