# CP3: đo latency của CÙNG một việc (tính home/office cho một user) theo hai cách gọi Lambda batch.
#   - Đồng bộ (sync, RequestResponse): máy gửi và đứng chờ đến khi Lambda trả lời.
#   - Bất đồng bộ (async, Event): AWS nhận yêu cầu (trả 202) rồi Lambda tự chạy; kết quả xuất hiện trên S3 sau.
# Đo hai phần:
#   A. Từng việc một: mỗi user chạy sync rồi async, lặp -Repeat lần.
#      sync : client_s = thời gian chờ trả lời; lambda_total_s = thời gian trong Lambda (từ phản hồi).
#      async: submit_ms = thời gian gửi đến khi nhận 202; result_s = từ lúc gửi đến khi thấy file kết quả mới trên S3
#             (dò S3 mỗi khoảng 1-2 giây nên sai số khoảng ±2 giây).
#   B. Gửi dồn một lượt (bỏ qua bằng -SkipBurst): mọi user cùng lúc, đo tổng thời gian đến khi xong hết.
# Lưu ý: mỗi lần chạy GHI LẠI results/<model>/<user>.json của các user được chọn (cùng params nên nội dung như cũ,
# chỉ đổi computed_at). User chưa có file kết quả sẽ bị bỏ qua để không tạo file mới.
# Luôn gửi write_empty: user không ra home/office (như 170) vẫn được ghi file, nếu không async sẽ chờ mãi một file không bao giờ được ghi.
# Cách chạy (thư mục Home_Office, đã aws login --profile home-office):
#   .\batch\sync_async_latency.ps1                         6 user mặc định (nhỏ -> lớn), 3 lần, khoảng 15-20 phút
#   .\batch\sync_async_latency.ps1 -Repeat 1 -SkipBurst    chạy thử nhanh
#   .\batch\sync_async_latency.ps1 -Users 170,153
# Kết quả: batch\runs\sync_async_<giờ>\sync_async.csv và bảng tóm tắt in ra màn hình.
param(
    [string[]]$Users = @("170", "155", "028", "017", "167", "153"),   # số điểm GPS: 4,4 nghìn -> 2,16 triệu
    [string]$Model = "dbscan-v2",
    [int]$Repeat = 3,
    [int]$WaitSec = 600,       # chờ tối đa cho một kết quả async
    [switch]$SkipBurst
)
. "$PSScriptRoot\..\deploy\common.ps1"

# PowerShell đọc 028 thành số 28: đưa về 3 chữ số cho khớp tên file.
$Users = @($Users | ForEach-Object { "$_" -split "," } | Where-Object { $_ } |
    ForEach-Object { if ($_ -match '^\d+$') { "{0:D3}" -f [int]$_ } else { $_ } })

$dir = "batch/runs/sync_async_" + (Get-Date -Format "yyyyMMdd_HHmmss")
New-Item -ItemType Directory -Force $dir | Out-Null
$csv = "$dir/sync_async.csv"
"phase,mode,user,rep,client_s,submit_ms,result_s,lambda_total_s,cold_start,n_points,error" | Out-File $csv -Encoding ascii

function Add-Row($r) {
    ("{0},{1},{2},{3},{4},{5},{6},{7},{8},{9},{10}" -f $r.phase, $r.mode, $r.user, $r.rep, $r.client_s, $r.submit_ms,
        $r.result_s, $r.lambda_total_s, $r.cold_start, $r.n_points, $r.error) | Add-Content $csv -Encoding ascii
}

# Thời điểm sửa đổi cuối của file kết quả mỗi user (một lệnh cho cả thư mục). Dùng để biết file đã được ghi mới chưa.
function Get-ResultTimes {
    $raw = Aws s3api list-objects-v2 --bucket $Bucket --prefix "results/$Model/" --query "Contents[].[Key,LastModified,ETag]" --output json
    $m = @{}
    if ($LASTEXITCODE -eq 0 -and $raw) {
        foreach ($e in (($raw | Out-String) | ConvertFrom-Json)) {
            $m[[IO.Path]::GetFileNameWithoutExtension([string]$e[0])] = "$($e[1])|$($e[2])"
        }
    }
    return $m
}

# Gọi Lambda batch một lần. -Event: bất đồng bộ (chỉ gửi). Trả về thời gian gọi và phản hồi (nếu sync).
function Invoke-Batch([string]$User, [string]$Tag, [switch]$Event) {
    $payload = Join-Path $PWD "$dir/$Tag.payload.json"
    [IO.File]::WriteAllText($payload, (@{ user = $User; model = $Model; write_empty = $true } | ConvertTo-Json -Compress))
    $resp = Join-Path $PWD "$dir/$Tag.resp.json"
    $cli = @("lambda", "invoke", "--function-name", $BatchFn, "--payload", "fileb://$payload", "--cli-read-timeout", "900")
    if ($Event) { $cli += @("--invocation-type", "Event") }
    $cli += $resp
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $out = (Aws @cli 2>&1 | Out-String)
    $sw.Stop()
    $o = [ordered]@{ seconds = $sw.Elapsed.TotalSeconds; error = ""; total_s = ""; cold_start = ""; n_points = "" }
    if ($LASTEXITCODE -ne 0) { $o.error = ($out -replace "[\r\n,]+", " ").Trim() }
    elseif ($Event) { if ($out -notmatch '"StatusCode":\s*202') { $o.error = "AWS không nhận yêu cầu" } }
    else {
        $r = $null
        try { $r = Get-Content $resp -Raw | ConvertFrom-Json } catch { }
        if (-not $r) { $o.error = "không có phản hồi" }
        elseif ($r.errorMessage) { $o.error = (($r.errorType + ": " + $r.errorMessage) -replace "[\r\n,]+", " ") }
        else { $o.total_s = $r.total_s; $o.cold_start = $r.cold_start; $o.n_points = $r.n_points }
    }
    return [pscustomobject]$o
}

function Median([double[]]$x) {
    if (-not $x -or $x.Count -eq 0) { return [double]::NaN }
    $s = @($x | Sort-Object); $n = $s.Count
    if ($n % 2) { return $s[($n - 1) / 2] } else { return ($s[$n / 2 - 1] + $s[$n / 2]) / 2 }
}

# ---- Chỉ giữ user đã có file kết quả ----
$times = Get-ResultTimes
$skip = @($Users | Where-Object { -not $times.ContainsKey($_) })
if ($skip) { Write-Host "Bỏ qua (chưa có file kết quả, không muốn tạo mới): $($skip -join ', ')" -ForegroundColor Yellow }
$Users = @($Users | Where-Object { $times.ContainsKey($_) })
if (-not $Users) { throw "Không còn user nào để đo" }
Write-Host "Model $Model, user: $($Users -join ', '), lặp $Repeat lần. Log: $csv"

# ---- A. Từng việc một ----
Write-Step "A. Từng việc một (sync rồi async cho mỗi user)"
$points = @{}
foreach ($u in $Users) {
    for ($rep = 1; $rep -le $Repeat; $rep++) {
        # Sync: gửi và chờ.
        $s = Invoke-Batch $u "A_sync_${u}_$rep"
        if ($s.n_points -ne "") { $points[$u] = $s.n_points }
        Add-Row @{ phase = "A"; mode = "sync"; user = $u; rep = $rep; client_s = [math]::Round($s.seconds, 2); submit_ms = "";
                   result_s = [math]::Round($s.seconds, 2); lambda_total_s = $s.total_s; cold_start = $s.cold_start; n_points = $s.n_points; error = $s.error }
        Write-Host ("  {0} lần {1} sync : chờ {2,6:N1} s (trong Lambda {3} s, cold={4}) {5}" -f $u, $rep, $s.seconds, $s.total_s, $s.cold_start, $s.error)

        # Async: gửi, rồi dò S3 đến khi file kết quả đổi.
        Start-Sleep -Seconds 2       # để lần ghi async chắc chắn khác giây với lần ghi sync vừa rồi
        $before = (Get-ResultTimes)[$u]
        $t0 = [Diagnostics.Stopwatch]::StartNew()
        $a = Invoke-Batch $u "A_async_${u}_$rep" -Event
        $resultS = ""; $err = $a.error
        if (-not $err) {
            while ($t0.Elapsed.TotalSeconds -lt $WaitSec) {
                Start-Sleep -Milliseconds 500
                if ((Get-ResultTimes)[$u] -ne $before) { $resultS = [math]::Round($t0.Elapsed.TotalSeconds, 2); break }
            }
            if ($resultS -eq "") { $err = "không thấy kết quả sau $WaitSec s (xem DLQ $Dlq)" }
        }
        Add-Row @{ phase = "A"; mode = "async"; user = $u; rep = $rep; client_s = ""; submit_ms = [math]::Round($a.seconds * 1000);
                   result_s = $resultS; lambda_total_s = ""; cold_start = ""; n_points = $points[$u]; error = $err }
        Write-Host ("  {0} lần {1} async: gửi {2,6:N0} ms, có kết quả sau {3} s {4}" -f $u, $rep, ($a.seconds * 1000), $resultS, $err)
    }
}

# ---- B. Gửi dồn một lượt ----
if (-not $SkipBurst) {
    Write-Step "B. Gửi dồn: mọi user cùng lúc"
    # Sync: mở một tiến trình aws.exe cho mỗi user, máy chờ đến khi tất cả trả lời.
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $procs = foreach ($u in $Users) {
        $payload = Join-Path $PWD "$dir/B_sync_$u.payload.json"
        [IO.File]::WriteAllText($payload, (@{ user = $u; model = $Model; write_empty = $true } | ConvertTo-Json -Compress))
        $cli = @("lambda", "invoke", "--function-name", $BatchFn, "--payload", "fileb://$payload", "--cli-read-timeout", "900",
                 "--region", $Region, "--profile", $Profile, (Join-Path $PWD "$dir/B_sync_$u.resp.json"))
        $p = Start-Process -FilePath "aws.exe" -ArgumentList $cli -NoNewWindow -PassThru `
            -RedirectStandardOutput "$dir/B_sync_$u.out.txt" -RedirectStandardError "$dir/B_sync_$u.err.txt"
        $null = $p.Handle
        [pscustomobject]@{ User = $u; Proc = $p; Done = "" }
    }
    while (@($procs | Where-Object { $_.Done -eq "" }).Count) {
        Start-Sleep -Milliseconds 500
        foreach ($x in $procs) { if ($x.Done -eq "" -and $x.Proc.HasExited) { $x.Done = [math]::Round($sw.Elapsed.TotalSeconds, 2) } }
    }
    $syncAll = [math]::Round($sw.Elapsed.TotalSeconds, 2)
    foreach ($x in $procs) {
        $e = if ($x.Proc.ExitCode -ne 0) { "aws.exe lỗi, xem $dir/B_sync_$($x.User).err.txt" } else { "" }
        Add-Row @{ phase = "B"; mode = "sync"; user = $x.User; rep = 1; client_s = $x.Done; submit_ms = ""; result_s = $x.Done;
                   lambda_total_s = ""; cold_start = ""; n_points = $points[$x.User]; error = $e }
    }
    Write-Host ("  sync : xong hết sau {0} s (máy phải giữ {1} kết nối mở suốt thời gian đó)" -f $syncAll, $Users.Count)

    # Async: gửi lần lượt từng yêu cầu (mỗi cái dưới 1-2 giây), rồi dò S3 đến khi mọi file đổi.
    Start-Sleep -Seconds 2
    $before = Get-ResultTimes
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $submitMs = @{}; $doneAt = @{}
    foreach ($u in $Users) {
        $a = Invoke-Batch $u "B_async_$u" -Event
        $submitMs[$u] = [math]::Round($a.seconds * 1000)
        if ($a.error) { $doneAt[$u] = "LỖI: $($a.error)" }
    }
    $sentAll = [math]::Round($sw.Elapsed.TotalSeconds, 2)
    while ($doneAt.Count -lt $Users.Count -and $sw.Elapsed.TotalSeconds -lt $WaitSec) {
        Start-Sleep -Milliseconds 500
        $now = Get-ResultTimes
        foreach ($u in $Users) { if (-not $doneAt.ContainsKey($u) -and $now[$u] -ne $before[$u]) { $doneAt[$u] = [math]::Round($sw.Elapsed.TotalSeconds, 2) } }
    }
    $asyncAll = [math]::Round($sw.Elapsed.TotalSeconds, 2)
    foreach ($u in $Users) {
        $d = if ($doneAt.ContainsKey($u)) { $doneAt[$u] } else { "" }
        $e = if ($d -eq "") { "không thấy kết quả sau $WaitSec s" } elseif ("$d" -like "LỖI*") { $d } else { "" }
        if ($e) { $d = "" }
        Add-Row @{ phase = "B"; mode = "async"; user = $u; rep = 1; client_s = ""; submit_ms = $submitMs[$u]; result_s = $d;
                   lambda_total_s = ""; cold_start = ""; n_points = $points[$u]; error = $e }
    }
    Write-Host ("  async: gửi xong cả {0} yêu cầu sau {1} s (sau đó tắt máy cũng được), có đủ kết quả sau {2} s" -f $Users.Count, $sentAll, $asyncAll)
}

# ---- Tóm tắt phần A (trung vị theo user) ----
Write-Step "Tóm tắt phần A (trung vị của $Repeat lần)"
$rows = Import-Csv $csv | Where-Object { $_.phase -eq "A" -and -not $_.error }
"{0,-6} {1,10} {2,14} {3,16} {4,14} {5,18}" -f "user", "điểm GPS", "sync chờ (s)", "trong Lambda (s)", "async gửi (ms)", "async có KQ (s)"
foreach ($u in $Users) {
    $s = @($rows | Where-Object { $_.user -eq $u -and $_.mode -eq "sync" })
    $a = @($rows | Where-Object { $_.user -eq $u -and $_.mode -eq "async" })
    "{0,-6} {1,10} {2,14:N1} {3,16:N1} {4,14:N0} {5,18:N1}" -f $u, $points[$u],
        (Median @($s | ForEach-Object { [double]$_.client_s })),
        (Median @($s | Where-Object { $_.lambda_total_s } | ForEach-Object { [double]$_.lambda_total_s })),
        (Median @($a | ForEach-Object { [double]$_.submit_ms })),
        (Median @($a | Where-Object { $_.result_s } | ForEach-Object { [double]$_.result_s }))
}
$bad = @(Import-Csv $csv | Where-Object { $_.error })
if ($bad) { Write-Host "Có $($bad.Count) dòng lỗi, xem cột error trong $csv" -ForegroundColor Yellow }
Write-Host "Chi tiết: $csv"
