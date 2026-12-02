# Nhật ký quyết định (bản hiện hành)

**2026-11-07:** mọi ngưỡng chọn trước ngày này (trên bản chia cũ có rò rỉ, D17, hoặc trên toàn bộ 182 user) đã bị xoá. Ngưỡng chọn lại ở `notebooks/tuning/` (chỉ nhóm validation), đã chốt 07–09/11 và ghi trong `assumptions.md`; hằng số trong code và `params/*.json` là các giá trị đã chốt. Test chạy một lần ngày 09/11 (D19). Phần triển khai lên AWS (CP2): D21–D28. Phục vụ, giám sát và drift (CP3): D29–D33. Việc để sau: D34.

Mã D1, D2, ... giữ nguyên; mã đã bỏ (D6, D10, D11, D15) không dùng lại. Ngưỡng và giả định: `notes/assumptions.md`.

## Quy trình

### D2. Khảo sát mô tả tách khỏi bước chọn ngưỡng
Thứ tự: (1) khảo sát mô tả trên toàn bộ 182 user (`notebooks/survey/` 01–04), không chọn ngưỡng; (2) chia validation / test (D17); (3) chọn ngưỡng chỉ trên validation (`notebooks/tuning/` 05–13); (4) test chạy một lần (`notebooks/test/15_test`, D19). Ngưỡng chọn xong ghi ở `assumptions.md`, mỗi ngưỡng dẫn về mục EDA làm căn cứ.

### D1. Chuyển dữ liệu thô sang `data/interim` một lần
Đọc mọi file `.plt` bằng `read_plt`, ghi ra định dạng nhị phân; EDA và các bước lọc đều đọc từ đây. `data/interim` chỉ đổi định dạng, không lọc.

## Dữ liệu và làm sạch

### D3. Thứ tự các bước lọc, xử lý từng file `.plt`
(1) xóa lỗi dữ liệu (A2), (2) xử lý timestamp trùng (A3), (3) xóa outlier (A5, A6), (4) thêm giờ địa phương (A9). Không cắt segment: khoảng trống và cú nhảy không quay về được để nguyên, bước sau tự ngắt ở khoảng trống (A7) khi cần tính tốc độ hay quãng đường.

### D4. Chỉ xóa khi biết chắc điểm nào sai
Xóa chỉ với lỗi dữ liệu, bản trùng, và chuỗi đi ra rồi quay về (hai điểm A, B hai bên khớp nhau nên biết X sai). Cú nhảy một chiều không biết bên nào sai nên không xóa.

### D5. Lọc outlier theo chuỗi `A → X1..Xk → B`
**Chốt 2026-11-07:** xoá theo số điểm của chuỗi (N), k ≤ 5, không theo thời gian: đếm điểm không phụ thuộc tần suất ghi. Chọn N = 5 (`tuning/07`); căn cứ và hạn chế: A6.

### D12. Giờ địa phương bằng thư viện múi giờ
`add_local_time` (`src/preprocess/local_time.py`) tra IANA bằng `timezonefinder` theo ô 0,5° (tại tâm ô, có cache) rồi đổi giờ bằng `zoneinfo`; thêm `tz_name`, `tz_offset_h`. Theo cuộc họp 3/11. Không kiểm thêm; ô 0,5° là xấp xỉ (A9).

## Stay point và địa điểm

### D7. Stay point theo Li et al. (2008), chạy liền qua khoảng trống
Thuật toán Li et al. (2008) chạy trên toàn bộ dữ liệu đã lọc của user (gộp các file, sắp theo thời gian), chỉ ngắt ở khoảng trống dài hơn max gap. Khác bài gốc: thời lượng và tâm tính trên các điểm thực sự nằm trong bán kính; stay ở cuối dữ liệu vẫn được ghi nhận. Chạy liền qua khoảng trống để giữ gap-stay (A12). D = 200 m, T = 30 phút (A14), max gap 24 giờ (D16): chốt 2026-11-07.

### D8. Gom địa điểm v1: tham lam quanh điểm neo
Stay dài nhất chưa gán làm tâm, gom mọi stay chưa gán trong bán kính (A15, 200 m); `place_id` đánh theo tổng thời gian, 0 là nơi ở lâu nhất. Đây là phiên bản heuristic cho CP1; v2 (DBSCAN) chỉ thay bước này.

### D9. Kiểm D, T bằng nhãn phương tiện
Giá trị khởi điểm của bài gốc; kiểm bằng tỷ lệ bị nhận nhầm là stay trong các đoạn có nhãn đang di chuyển (`tuning/09`, A14). Không quét lưới trên toàn bộ dữ liệu vì chậm và không có đáp án để chấm.

### D13. Điểm neo của stay point: `h1_mean`
**Chốt 2026-11-07: dùng `h1_mean`.** Căn cứ `tuning/10` (validation 115 user): giảm 47% số cặp stay bị tách (1.095 xuống 578), giảm 5,4% số stay; đổi lại nhận nhầm di chuyển tăng 1,0 điểm % (10,4% lên 11,4%) và bán kính 95% trung vị tăng 119 lên 157 m. Chọn vì ít tách stay hơn và dễ giải thích.
`detect.detect_stays_h1`, `detect.mean_center`: chạy Li, dời neo vào điểm GPS gần nhất với trung bình vĩ độ và trung bình kinh độ của stay Li (không trọng số), mở rộng hai phía, chỉ nhận nếu không ngắn hơn stay của Li. Các cách đã thử và bỏ trước đây (`h1_keep`, `h2`, `h3`, ngắt stay khi hai đầu khoảng trống xa nhau) không còn trong code; nếu cần so lại thì phải làm lại.

### D16. Max gap (`MAX_GAP_S`)
**Chốt 2026-11-07: 24 giờ, là quy ước, không phải tối ưu.** Đo ở `tuning/11` (validation 115 user): tỉ lệ hai đầu khoảng trống gần nhau (≤ 200 m) giảm dần theo độ dài (62% ở 0,5–2 giờ, 28% ở 12–24 giờ, 20% ở 24–36 giờ), không có điểm gãy; cắt ở 12 giờ làm 22% user mất bằng chứng đêm và home đổi nơi ở 36% user; 24 giờ giữ 76,6% giờ đêm (trung vị). Không có đáp án để chứng minh một mức là đúng (A13); gán nhãn tay cũng phải suy từ chính dữ liệu GPS. Đo ở `tuning/11` (mục 2): bằng chứng đêm theo mức, độ nhạy khi đổi mức, tỉ lệ hai đầu khoảng trống gần nhau. Khi chọn phải ghi đúng là quy ước nằm trong vùng ổn định (nếu có), không nói là tối ưu.

### D20. Gom địa điểm v2: DBSCAN, `eps` = 200 m, `min_samples` = 1
**Chốt 2026-11-09: `eps` = 200 m; `min_samples` = 1.** `src/places/cluster_v2.py`, chọn ở `notebooks/tuning/14_place_eps.ipynb` (validation 115 user). v2 chỉ thay bước 6; stay point (bước 5) và bỏ phiếu (bước 7) giữ nguyên.
- **Cách gom:** `DBSCAN(eps, min_samples=1)`, tức hai stay cùng một địa điểm nếu nối được qua chuỗi stay mà mỗi cặp liền kề cách nhau ≤ `eps`. Không có điểm neo hay hình tròn, không phụ thuộc thứ tự, không có nhiễu (mọi stay có địa điểm, như v1). Viết bằng numpy, khớp scikit-learn trên dữ liệu giả lập.
- **Không có ngưỡng giờ hay số stay tối thiểu:** mỗi stay đã ≥ 30 phút (A14), ngưỡng phiếu ở bước 7 (A11) lo phần còn lại; tính cộng dồn giờ ở đây là tính trùng, và gap-stay làm một nơi qua ngưỡng chỉ nhờ một lần tắt máy.
- **Căn cứ `eps`** (bảng 1, 2 của notebook 14): stay của cùng một nơi home cách tâm p95 = 151 m, p99 = 196 m. Quét `eps` ∈ {100, 150, 200, 300, 500}: confidence home trung vị tăng mạnh đến 150 m rồi phẳng (v1 89,2; 150 m: 97,2; 200 m: 98,0; 300 m: 98,0), trong khi số user home đổi so với v1 (6, 6, 7, 9, 12), số user bị gộp home với office mới (1, 3, 3, 4, 6) và đường kính home p95 (468, 682, 798, 1062, 1676 m) tăng dần theo `eps`. 150 và 200 m chênh nhau khoảng 1 user nên không phân biệt được; chọn 200 m cho khớp D và A15 và phủ 99% stay. **Là quy ước trong vùng ổn định, không phải tối ưu.**
- **So với v1 ở 200 m:** office không đổi ở user nào; home cùng chỗ ở 108/115 user (93%). Trong 7 user đổi home: 2 user (042, 083) vốn `unstable_home` ở v1 (hai nơi cách nhau gần 3 km, phiếu ngang nhau); 4 user (078, 101, 007, 038) là `home_eq_office` ở cả hai bản, tâm dịch 231–456 m vì cụm to ra; 1 user (073) là gộp nhầm rõ ràng (v1: home và office cách 362 m; v2 gộp thành một cụm đường kính 881 m, dù 40 phiếu đêm và 29 phiếu ngày). Gộp mới tổng cộng 3 user (073, 083, 179); 083 và 179 chỉ có 4 và 7 phiếu ngày làm việc.
- **Hạn chế:** (1) không có nhãn (A13), nên chưa biết v2 đúng hơn hay sai hơn ở 7 user đổi. (2) Confidence tăng khi gộp cụm là hệ quả của cách tính (phiếu dồn vào ít nơi hơn), kể cả khi gộp nhầm; độ ổn định (chẵn/lẻ, nửa đầu/nửa sau) không đổi theo `eps`. Không dùng mức tăng confidence làm bằng chứng v2 tốt hơn. (3) Chaining: cụm home lớn nhất rộng 1070 m ở 200 m, và p95 đường kính đã 468 m ngay ở `eps` = 100 m (lớn hơn trần ~400 m của v1), nên đây là chuỗi stay dày chứ không chỉ do chọn `eps`. (4) `min_samples` > 1 (đếm số lần ghé, gồm chính stay đó) đã quét ở `eps` = 200 m (bảng 3, `tuning/14`, validation 115 user) và **không lợi**: stay bị coi là nhiễu 20,4% / 28,1% / 36,0% (`min_samples` = 2 / 3 / 5), số user mất home so với `min_samples` = 1 là 12 / 15 / 29 và mất office 6 / 9 / 18, gộp mới so với v1 tăng từ 3 lên 4 / 6 / 8, đường kính home p95 không giảm (798 lên 833 / 841 / 867 m). Cột "hết phiếu" giảm giả tạo vì user mất hết địa điểm được gắn cờ riêng. Nên giữ `min_samples` = 1.
- **Vì sao vẫn làm v2:** CP2 cần ít nhất hai version (heuristic và clustering); v2 sửa được về nguyên tắc lỗi phụ thuộc thứ tự và tròn cố định của v1 (D8, A15). Hai bản giống nhau ở 93% home và 100% office, nên là cặp version rủi ro thấp để demo deploy strategy.

## Chia dữ liệu và bước home/office

### D17. Chia validation / test theo user, là bước đầu tiên sau khảo sát
`src/eda/split.py`: chia theo user, không theo thời gian. Kết quả `data/split/users.csv`; mọi EDA chọn ngưỡng (notebook 05–13) chỉ đọc `split.val_users()`; pipeline làm sạch, stay, địa điểm vẫn chạy cho mọi user. Nhóm test dành cho đánh giá một lần (D19).

**Chia lại ngày 2026-11-07: đổi tên validation / test, gom user trùng file, cân bằng theo phân phối và nhãn, tách khảo sát và tuning.**
- *Vì sao chia lại:* bản chia đầu không xét việc một số user có file `.plt` giống hệt từng byte với user khác (khoảng 6–8% dữ liệu thô): 17/60 user test dính dữ liệu trùng với nhóm kia. Kiểm tra trùng chỉ so md5 file, không đọc vị trí hay giờ giấc, nên không phải chọn ngưỡng và làm được trên toàn bộ dữ liệu trước khi chia.
- *Cách chia (`split.py`, seed 20261107):* user có chung file (trực tiếp hoặc qua người khác) thuộc một cụm và vào cùng một nhóm. Chọn cách gán cụm bằng simulated annealing để phần test sát 1/3 ở các đại lượng: số user, số ngày, số file, số user có nhãn, số đoạn nhãn theo nhóm phương tiện (walk, bike, bus, car, rail, other), số user ở từng tứ phân vị số ngày. Chỉ dùng số đếm (tên file, dòng `labels.txt`, md5), không đọc quỹ đạo. Cụm có tổng số ngày vượt 1/6 tổng toàn bộ (cụm 15 user) cố định vào validation, vì nếu vào test thì một nhóm user chép lẫn nhau chiếm phần lớn test.
- *Lọc bản sao trước, rồi chia (chốt 2026-11-07):* user gần như toàn bộ là bản sao (`mostly_copy`, từ 90% file chép từ user khác) bị loại trước khi chia (cột `excluded`, `group = excluded`), chỉ giữ một đại diện cho mỗi nhóm bản sao: user 057 đại diện cho 057/094/150 (giống nhau hoàn toàn, không có bản gốc); user 075 được giữ vì có 509 đoạn nhãn riêng (quy tắc `KEEP_LABELS = 100` đoạn nhãn). 10 user bị loại: 059, 070, 088, 094, 108, 109, 124, 127, 150, 156. Lý do: không đếm đôi cùng một dữ liệu (không phải rò rỉ: cụm luôn cùng một nhóm). Chỉ dùng md5 file và số dòng `labels.txt`.
- *Kết quả (172 user được chia):* **115 validation / 57 test**; test chiếm 33,1% user, 32,2% ngày, 32,9% file, 35,4% user có nhãn (23/65), 30,5% đoạn nhãn. Theo nhóm phương tiện: walk 28,4%, bike 35,5%, bus 38,7%, rail 39,8%, **car chỉ 16,2%** (car tập trung ở cụm 15 user nằm cố định trong validation; không cân được nếu không tách cụm). 18 cụm từ 2 user (52 user), không cụm nào bị tách. Survey 01–04 vẫn chạy trên toàn bộ 182 user. Notebook tuning 05–08 đã chạy trên bản chia trước nên phải chạy lại.
- *Hạn chế còn lại:* cụm 15 user chỉ nằm ở validation nên validation chứa nhiều dữ liệu của các user chép lẫn nhau (cụm 15 user), nên thống kê gộp ở validation lệch về nhóm đó. Mọi số và ngưỡng cũ thuộc bản chia cũ nên không dùng nữa.

### D14. Gap-stay ở bước home/office: không có quy tắc riêng theo mục đích
**Chốt sau `tuning/13`.** Giữ gap-stay như bước stay (A12), không áp quy tắc "gap qua đêm cho home, gap ban ngày cho office", không học giờ nghỉ của từng user; mọi gap-stay tham gia bỏ phiếu như stay thường, cờ ở D18 cho user thiếu bằng chứng. Căn cứ (`tuning/13`, validation): trung vị 98,2% giờ đêm của nơi home và 97,1% giờ hành chính của nơi office đến từ gap, nên kết quả gần như hoàn toàn dựa vào gap-stay; nhưng chỉ 12 user có đáp án từ GPS cho home (4 cho office), gap qua đêm nằm ở home chỉ 47–50%, không độ dài nào đạt mốc 90%. Không đủ bằng chứng để đặt quy tắc riêng, nên giữ cách hiện tại và báo mức dựa vào gap bằng `gps_share` cùng các cờ.

### D18. Bỏ phiếu home / office theo ngày, khung theo dữ liệu, có confidence
Mã: `src/places/home_office_conf.py`, chạy `python -m src.places.home_office_conf` (mặc định nhóm validation, ghi `outputs/home_office_v1_val.csv`; `--test` chỉ nhóm test theo D19, `--all` cả hai).
- **Khung (A10):** đêm cho home, ngày làm việc T2–T6 cho office; mốc giờ chốt 2026-11-07: đêm 20–7h, làm việc 9–18h (A10). Giờ địa phương, tính theo số phút chồng lên khung.
- **Phiếu:** mỗi đêm một phiếu home, mỗi ngày làm việc một phiếu office, cho nơi có nhiều phút nhất (ít nhất 60 phút, A11). Home là nơi nhiều phiếu đêm nhất; office là nơi nhiều phiếu ngày làm việc nhất. Nếu office trùng home thì `office = None`, cờ `home_eq_office`.
- **Lịch lễ:** `src/preprocess/calendar_cn.py` (ngày nghỉ T2–T6 và ngày làm bù T7/CN 2007–2012, sinh từ thư viện `chinesecalendar`, chưa đối chiếu nguồn gốc). Chỉ áp dụng cho user có vị trí trung vị của stay trong hộp thô quanh Trung Quốc; user khác dùng T2–T6. Chỉ ảnh hưởng phiếu office.
- **Confidence:** tính bằng %, lấy mẫu lại (bootstrap): bốc lại ngẫu nhiên, có hoàn lại, đúng số đêm (hoặc ngày làm việc) có phiếu của user, bỏ phiếu lại, lặp N lần (200, hạt giống 20261106); confidence = % lần vẫn ra cùng nơi (hoà thì chia đều). Một con số. Dưới số phiếu tối thiểu (A11, 7, chốt 2026-11-07 như quy ước): vẫn trả home / office, confidence để trống, cờ `few_nights` / `few_workdays`. Đây là độ chắc của quy tắc, không phải xác suất đúng (A13).
- **Cờ:** `no_stays`, `no_night`, `no_workday`, `few_nights`, `few_workdays`, `home_eq_office`, `unstable_home`, `unstable_office`.
- **Chưa làm:** giả định mỗi user một home cho cả thời gian dữ liệu (chuyển nhà chưa có cờ riêng; không thêm cờ `home_moved`); `cluster_v1` có thể cắt đôi một nơi (để v2 DBSCAN); chưa xử lý riêng ca đêm và WFH ngoài cờ `home_eq_office`.
- **Kết quả chạy:** đã chạy 2026-11-09 trên validation và test cho v1 và v2: `outputs/home_office_v1_val.csv`, `home_office_v2_val.csv`, `home_office_v1_test.csv`, `home_office_v2_test.csv`.

### D19. Kiểm tra trên nhóm test: chạy một lần sau khi khoá cấu hình
Chạy bằng `notebooks/test/15_test.ipynb` (T1 in cấu hình, T2–T4 đặt validation và test cạnh nhau). Quy trình:
1. **Khoá cấu hình:** ghi ngày khoá và toàn bộ giá trị đã chọn ở tuning vào đây.
2. **Chạy một lần:** `python -m src.places.home_office_conf --test --version v1` và `--version v2` (ghi `outputs/home_office_v1_test.csv`, `home_office_v2_test.csv`), lưu file riêng, không ghi đè kết quả validation.
3. **Đo đúng những thước đo đã dùng ở validation, đặt cạnh số validation:** tỉ lệ stay báo nhầm theo nhãn phương tiện; tỉ lệ có home / office và các cờ; phân bố confidence; nửa đầu / nửa sau trùng nơi theo mức confidence (notebook 13, mục 4).
4. **Không sửa gì sau khi xem số test.** Lệch nhiều so với validation thì ghi là hạn chế. Nếu vẫn sửa thì số test cũ không còn là số test, phải ghi rõ.

**Trạng thái: đã chạy một lần ngày 2026-11-09**, cho cả v1 và v2 (`outputs/home_office_v1_test.csv`, `home_office_v2_test.csv`); số và kết luận ở `notebooks/test/15_test.ipynb`. Hạn chế ghi nhận: v2 gộp home với office mới ở 6 trong 56 user test (validation 3 trong 108). Không chạy lại và không sửa ngưỡng dựa trên số test; sửa v2 thì phải tuning lại trên validation và ghi rõ số test này không còn sạch. (Lần chạy ngày 2026-11-06 thuộc bản chia cũ nên đã bỏ.) Test chỉ đo độ ổn định và khả năng lặp lại trên user mới, không đo độ đúng vì không có nhãn home / office (A13). Không làm gán tay (chốt 2026-11-06).

## Triển khai lên AWS (CP2)

Quy trình, từng file và lệnh: `deploy/README.md`, `deploy/terraform/README.md`.

### D21. Tính trước theo lô, API chỉ tra cứu; chạy serverless (Lambda + API Gateway)
**Chốt 2026-11-13, thay phương án ECS Fargate trong slide phương án ngày 10/11 (nay gộp vào `reports/cp2_bao_cao.html`).**
- **Cách làm:** Lambda batch (image, 2048 MB, tối đa 15 phút) tính home / office cho từng (user, version) và ghi `results/<version>/<user>.json` trên S3; API Gateway HTTP API gọi Lambda tra cứu (zip, 256 MB) chỉ đọc file đó. API không chạy model trong request.
- **Vì sao:** chạy model nặng (user lớn nhất 2,16 triệu điểm, hơn 1 phút) nên không hợp làm trong request; home / office ít đổi (A17); lưu lượng thấp (A18) nên trả tiền theo lần gọi rẻ hơn máy chạy 24/7 (ECS Fargate + ALB ước 58–81 USD/tháng). Không cần load balancer: Lambda tự chạy nhiều bản song song.
- **Đổi kèm:** bỏ upload GPS qua API (`POST /v1/infer`), API chỉ còn `GET /health` và `GET /v1/users/{user_id}/home-office` (`api/openapi.yaml` 1.0.0-cp2). Bản FastAPI cũ đã xoá (17/11).
- **Hạn chế:** cold start khoảng 0,6 giây ở lần gọi đầu (D26); kết quả chỉ mới nhất tới lần chạy batch gần nhất.

### D22. Batch phục vụ chạy cho mọi user, không chia validation / test
**Chốt 2026-11-16.** `batch/run_batch.ps1` lấy danh sách từ thư mục GPS (182 user), không bỏ 10 user bản sao. Chia tập (D17) và test một lần (D19) chỉ để đánh giá; phục vụ thì API phải trả cho mọi user. Không sửa ngưỡng sau khi thấy kết quả nhóm test, nên số test 09/11 vẫn giữ nguyên giá trị.
Kết quả 16/11: 364 lần gọi, 0 lỗi, mỗi version 166 user có kết quả; 16 user không có stay hoặc không đủ đêm / ngày làm việc nên không ghi file, API trả 404 `user_not_found`.

### D23. Hạ tầng bằng Terraform; dữ liệu và image để ngoài
**Chốt 2026-11-13.** `deploy/terraform/` quản lý 2 Lambda, role (quyền S3 tối thiểu), hàng đợi lỗi, API Gateway, Cognito, registry-sync, dashboard, alarm, ngân sách. Bucket S3 và kho ECR chỉ đọc (data source) nên `terraform destroy` không xoá được dữ liệu; provider khoá vào đúng tài khoản 451071929893. Chuyển từ script PowerShell bằng `import` (17 tài nguyên, 0 xoá), sau đó xoá script cũ. Image build trong CloudShell và dữ liệu upload bằng script, ngoài Terraform.

### D24. Model registry: SageMaker Model Registry, API đọc bản sao ở S3
**Chốt 2026-11-16.** Group `home-office`, mỗi version một Model Package (con trỏ tới `params.json`, thư mục kết quả, commit, tham số, image). Đúng một version `Approved` = version mặc định của API.
- `register_models.py set-default <v>` vừa duyệt trên registry vừa ghi `results/_default.json`; Lambda tra cứu chỉ đọc file này (nhớ 60 giây), không gọi registry ở mỗi request (nhanh, ít phụ thuộc). Đổi version mặc định chỉ qua lệnh này để registry và API không lệch nhau.
- Chọn SageMaker thay MLflow: dịch vụ có sẵn, không phải dựng máy chủ, cùng tài khoản và IAM. Không có phần theo dõi thí nghiệm như MLflow; dự án không dùng MLflow.
- Số Version do AWS tự tăng theo thứ tự tạo, không sửa được. Lần đăng ký đầu (16/11) theo thứ tự chữ cái nên `dbscan-v2` thành Version 1; 18/11 xoá group (`reset --yes`) và đăng ký lại theo `MODEL_ORDER` để Version 1 = `heuristic-v1`, Version 2 = `dbscan-v2`. Lambda và canary không dùng ARN hay số Version của registry nên không bị ảnh hưởng.
- **Vai trò (chốt 2026-11-19):** registry `Approved` = model gốc (base) cho mọi user; model ứng viên đặt ở `canary_model` (thường còn `PendingManualApproval`) và phải có trong registry, không thì Lambda tra cứu bỏ qua (log `canary_model_not_registered`). `_default.json` gồm `default_model_version` và `registered` (mọi version không bị `Rejected`).
- **Registry điều khiển API (chốt 2026-11-19):** EventBridge rule `home-office-registry-change` (sự kiện đổi trạng thái Model Package của group `home-office`) gọi Lambda `home-office-registry-sync`, ghi lại `results/_default.json`. Duyệt (Approve) một version trong Studio là đủ để đổi model gốc, không cần `terraform apply`. Nhiều version Approved thì lấy version duyệt sau cùng; không còn version Approved thì giữ file cũ. Lambda này không bao giờ đổi trạng thái registry. Có alarm lỗi riêng.
- **Hiện tại:** `heuristic-v1` Approved (model gốc), `dbscan-v2` là ứng viên chạy canary 10% (D25). Không có nhãn để biết bản nào đúng hơn (A13); hai bản trùng home 93%, office 100% (D20). Nâng cấp = Approve `dbscan-v2` rồi đặt `canary_percent = 0`.

### D25. Deploy strategy: canary theo user trong code Lambda tra cứu
**Chốt 2026-11-19, thay canary bằng Lambda alias (chốt 16/11, nay là lịch sử).** API Gateway gọi thẳng Lambda tra cứu, không còn alias `live`. Lambda tra cứu (`api/lookup_handler.py`) tự chọn model cho từng user: `int(sha256("<salt>:<user_id>")[:8], 16) % 100 < CANARY_PERCENT` thì dùng `CANARY_MODEL`, không thì dùng model gốc (D24). `salt` mặc định là tên `canary_model`. Header trả về `X-Model-Version`, `X-Canary`.
- **Điều khiển:** `deploy/terraform/canary.auto.tfvars` (`canary_model`, `canary_percent`, `canary_salt`, `canary_simulate_error`, `lookup_pinned_version`). Đo bằng `api/canary_check.ps1` (gọi cả 182 user, đếm theo model): `dbscan-v2` ở 10% = 19 user.
- **Vì sao đổi:** alias chia theo request nên cùng một user lúc nhận model này lúc nhận model kia, kết quả nhảy qua lại trên màn hình; chia theo user thì mỗi user cố định một model (sticky), giống cách các công cụ feature flag làm. Alias hợp để canary **code**, canary theo user hợp để canary **model**. Chỉ dùng chia theo % bằng hash, không dùng danh sách user chọn tay (đã thử và bỏ 19/11).
- **Rollback:** `canary_percent = 0`. Nếu `canary_model` trùng model gốc thì canary tự tắt. `canary_simulate_error` làm riêng user canary trả 500 để demo alarm và rollback.
- **Shadow** chỉ giải thích (hợp so model khi không có nhãn), chưa cài. **Blue-green** là chuyển 0 → 100% một lần.
- **Hạn chế:** rollback bằng tay, chưa tự động theo alarm; đổi `CANARY_PERCENT` trên console sẽ bị lần `terraform apply` sau ghi đè.

### D26. Không giữ ấm Lambda tra cứu
**Chốt 2026-11-13.** Đo sau hơn 1 giờ không gọi: khởi động 496 ms + xử lý 139 ms ở lần đầu; khi ấm 24–36 ms. Chậm thêm khoảng 0,6 giây ở lần đầu là chấp nhận được với đồ án, nên bỏ lịch EventBridge gọi mỗi 5 phút (dù gần như miễn phí). Trước khi demo gọi `/health` một lần.

### D27. Theo dõi và chi phí
**Chốt 2026-11-16.** 3 alarm CloudWatch (Lambda tra cứu lỗi, Lambda batch lỗi, API ≥ 5 lỗi 5xx trong 5 phút) gửi email qua SNS (CP3 thêm alarm và dashboard: D31, D32); ngân sách 5 USD/tháng (email khi thật vượt 80% hoặc dự báo vượt 100%). Email để trong `deploy/terraform/terraform.tfvars`, không đưa lên git. Hàng đợi lỗi SQS của batch vẫn chạy nhưng bỏ khỏi sơ đồ trình bày (13/11).
- **Mail báo alarm (2026-12-02):** bỏ mail SNS gửi thẳng (JSON thô, mỗi lần đổi trạng thái một mail rời). Nay SNS `home-office-alerts` → Lambda `home-office-alert-mailer` (`alert_mailer/`, `deploy/terraform/alerts.tf`) → SES gửi mail HTML in đậm tên alarm, trạng thái, giờ VN, giá trị đo và ngưỡng. Cả 10 alarm gửi mail khi kêu và khi hết kêu. Mỗi lần kêu là một mail mới (tiêu đề có giờ kêu); mail OK là "Re: …" kèm In-Reply-To / References nên nằm chung luồng với mail ALARM của đúng đợt đó. Lambda nhớ mail ALARM ở `s3://…/alerts/<alarm>.json`, gửi OK xong thì xoá; OK mà không có đợt mở thì không gửi. SES ở sandbox: địa chỉ phải xác minh một lần. Chi phí gần 0 (SES 0,10 USD / 1000 mail).

### D28. Đăng nhập: Cognito User Pool, email + mật khẩu, JWT authorizer
**Chốt 2026-11-18** (thay thiết kế Google cũ, vốn chỉ nằm trên giấy). Cognito User Pool `home-office-users` (gói LITE, miễn phí), chỉ admin tạo tài khoản, mật khẩu ≥ 8 ký tự; app client không secret, luồng `USER_PASSWORD_AUTH`, token 60 phút. API Gateway gắn JWT authorizer vào route tra cứu (401 khi thiếu / sai token), `/health` mở. Lambda tra cứu (`AUTH_MODE=jwt`) so claim `custom:geolife_id` với `user_id` (403 nếu khác), nhóm `admin` xem mọi user; kiểm quyền trước khi đọc S3 nên người thường không dò được ai có kết quả.
Vì sao: (1) bỏ Google vì cần tạo OAuth client Google và Hosted UI, không thêm gì cho mục tiêu CP2; (2) dùng ID token chứ không dùng access token vì chỉ ID token mang thuộc tính riêng `custom:geolife_id` (đưa vào access token cần Lambda pre-token-generation và gói Essentials); (3) thuộc tính trên tài khoản thay cho bảng ánh xạ `sub` → `user_id` trong biến môi trường, vì admin đổi được bằng AWS CLI mà không deploy lại Lambda; app client không có quyền ghi thuộc tính này nên người dùng không tự đổi. App (mock app đặt xe) đăng nhập theo OAuth 2.0 Authorization Code + PKCE qua trang đăng nhập của Cognito (domain `home-office-<account>`, trang cổ điển có sẵn ở gói LITE, callback `http://localhost:8080/auth/callback`; chốt 18/11 theo yêu cầu Duy): app không thấy mật khẩu, đổi code lấy token ở phía server demo, trình duyệt chỉ giữ cookie phiên. `USER_PASSWORD_AUTH` giữ lại chỉ cho script thử. Tắt được bằng `auth_enabled = false`. Tài khoản demo: user002 / user153 / admin `@example.com` (`deploy/cognito_users.ps1`).

## Phục vụ, giám sát và drift (CP3)

### D29. Giữ batch tính sẵn (async) + tra cứu sync, có số đo
**Chốt 2026-11-20.** Đo từ máy ở Việt Nam tới Singapore, `dbscan-v2`, Lambda 2048 MB (`batch/sync_async_latency.ps1`, `api/latency.ps1`).
- **Tra cứu (sync):** trong Lambda trung vị 18 ms, p95 32 ms; phía client trung vị khoảng 265 ms, p95 khoảng 440 ms, gần bằng `/health`, nên phần lớn là đường mạng và API Gateway, không phải model hay bước kiểm JWT.
- **Tính một user, sync vs async (trung vị 3 lần):** user nhỏ 170 (4 nghìn điểm) chờ 1,3 s; user 167 chờ 32,9 s; user 153 (2,16 triệu điểm) chờ 72,5 s. Async gửi xong trong khoảng 1 s bất kể kích thước, nhưng có kết quả sau xấp xỉ sync (153: 74,1 s). Gửi dồn 6 user: sync giữ kết nối 74,8 s; async gửi xong 6,5 s, đủ kết quả sau 77,4 s.
- **Kết luận:** async không làm nhanh hơn, cái được là client không phải chờ, Lambda tự thử lại và lỗi hẳn vào DLQ. Sync qua API Gateway không phục vụ được user lớn vì vượt giới hạn 30 s của HTTP API (theo tài liệu AWS, chưa đo thực tế). Vì vậy giữ D21: tính trước bằng batch async, API chỉ tra cứu.
- **Hạn chế:** 6 user × 3 lần, đủ thấy xu hướng, chưa đủ cho p95; "async có kết quả" dò S3 nên sai số khoảng ±2 s; thời gian không tỉ lệ thuận với số điểm (167 ít điểm hơn 017 nhưng chậm gấp 3), nguyên nhân chưa kiểm.

### D30. Log theo từng model bằng EMF; dashboard `home-office`
**Chốt 2026-11-21, gọn lại 2026-11-25.** Mỗi request tra cứu ghi một dòng log JSON dạng EMF (`lookup_request`: model, canary, user, status, latency), CloudWatch tự tách thành metric `HomeOffice/Lookup` `Requests` theo `ModelVersion` và `Canary` / `Status`. `/health` không ghi. `user_id` chỉ nằm trong log, không làm dimension (mỗi tổ hợp dimension là một metric tính tiền). Dashboard 16 ô (`deploy/terraform/dashboard.tf`): API, Lambda tra cứu, theo model / canary (dùng `SEARCH` nên model mới tự hiện), batch, 3 ô drift (D32), trạng thái 10 alarm. Bảng chi tiết theo model đọc bằng Logs Insights.
Vì sao EMF: không phải gọi `PutMetricData` trong request (không tăng độ trễ, không cần thêm quyền); log vẫn còn để tra từng request.

### D31. Alarm thêm ở CP3
**Chốt 2026-11-20.** Thêm vào D27: `home-office-lookup-latency-p95` (p95 thời gian Lambda tra cứu > 100 ms ở 3 trong 5 phút; trung vị đo được 18 ms, p95 32 ms), `home-office-batch-slow` (batch chạy > 300 s), `home-office-batch-dlq` (có ít nhất 1 việc vào DLQ). Dùng p95 và "3 trong 5" để một request chậm lẻ (cold start) không làm kêu. Chưa có alarm độ trễ phía API Gateway vì chưa có mốc đo phía server.

### D32. Drift: PSI trên đặc trưng đầu vào, ngưỡng lấy từ nhiễu khi không drift
**Chốt 2026-11-26.** Code `src/drift/`, notebook `notebooks/drift/16_drift_test.ipynb`, test `tests/test_drift.py`, alarm `deploy/terraform/drift.tf`.
- **Cách đo:** so phân phối của lần chạy mới với mốc (115 user validation, `dbscan-v2`) bằng PSI. Ngưỡng là p95 của PSI khi **không** drift (bootstrap theo cụm trên chính các user đó), không dùng mốc 0,25 quen thuộc vì với khoảng 100 user nhiễu tự nhiên của PSI đã lớn.
- **Ngưỡng và vai trò:** `PsiPointsPerDay` 0,05 (alarm); `PsiNightShare` 0,02 (alarm); `FilteredDiffPts` 1,0 điểm % (chênh % điểm bị lọc, alarm); `PsiMedianGap` 0,12 và `PctHomeChanged` chỉ để tham khảo, không làm alarm.
- **Thí nghiệm tiêm drift** (sửa dữ liệu GeoLife thật: giảm tần suất ghi, cộng giờ, bỏ điểm đêm, thêm nhiễu toạ độ, ghép hai user giả chuyển nhà; kèm lần không sửa làm đối chứng): mỗi số đo alarm kêu ngay ở mức nhẹ nhất của loại drift của nó, không sửa thì không kêu. Ngoại lệ: nhiễu toạ độ 20 m không làm kêu dù 9% user đổi home.
- **Vì sao bỏ alarm `PctHomeChanged`:** chia ngày chẵn / lẻ khi không có drift đã có 37% user dời home > 200 m, nên ngưỡng 5% không dùng được.
- **Alarm:** 3 alarm, hiện trên dashboard và từ 2026-12-02 gửi mail khi kêu / hết kêu như các alarm khác (D27), `treat_missing_data = ignore` vì số đo chỉ có khi có batch. Từ 2026-12-01, `run_batch.ps1` tự đo và đẩy sau batch không lỗi có `dbscan-v2` (trừ `-DryRun`, `-SkipDrift`): luôn đo đủ 115 user mốc trên GPS thật trong S3, kể cả khi chỉ chạy vài user, vì ngưỡng chỉ đúng cho cả nhóm. Đo lỗi chỉ cảnh báo. Đã thử alarm kêu được (đẩy bằng tay).
- **Hạn chế:** ngưỡng chọn và thí nghiệm làm trên cùng 115 user; bootstrap cùng user cho ngưỡng thấp hơn nhiều so với chia đôi ngẫu nhiên (0,17 / 0,32); chỉ đo drift đầu vào, không đo độ đúng (A13).

### D33. Không chạy batch theo lịch
**Chốt 2026-11-30.** Dữ liệu GeoLife là lịch sử cố định (2007–2012, A19), không có GPS mới, nên không dựng EventBridge → SQS → batch chạy định kỳ; batch chạy bằng tay (`batch/run_batch.ps1`) khi đổi model hoặc ngưỡng. Thiết kế này chỉ nêu là hướng làm khi có dữ liệu thật (D34).

## Việc để sau

### D34. Ngoài phạm vi đồ án
- Lịch chạy batch: EventBridge (cron) → SQS → Lambda batch, khi có dữ liệu mới liên tục (D33).
- Lambda `drift_check` tự chạy sau mỗi batch (thay bước `run_batch.ps1` đo trên máy dev), kèm alarm "drift không chạy" khi thiếu số quá lâu.
- Rollback canary tự động theo alarm; shadow deployment để so hai model khi không có nhãn.
- Cờ chuyển nhà (`home_moved`) và kết quả theo thời gian thay vì một home cho cả dữ liệu (D18, A17).
