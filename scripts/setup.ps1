# Reproducible venv + weights. Never touches the base environment.
# -Optional also installs requirements-optional.txt (the features the
# app prompts for, like the hello IR bridge); plain runs never do.
param([switch]$Optional)
$ErrorActionPreference = 'Continue'
Set-Location (Split-Path -Parent $PSScriptRoot)
$repo = (Get-Location).Path
Write-Host "installing into $repo"

# 1. locate a python 3.10+ interpreter (the venv will be built from it)
$py = $null
foreach ($candidate in @('py -3.10', 'py', 'python', 'python3')) {
    $cmd = $candidate -split ' '
    try {
        $ver = & $cmd[0] @($cmd[1..($cmd.Length-1)]) -c 'import sys; print(sys.version)'
        if ($LASTEXITCODE -eq 0) { $py = $candidate; break }
    } catch { continue }
}
if (-not $py) { Write-Error 'no python found; install python 3.10+' }

# 2. the venv? venv: project-local, the base env is never modified
if (-not (Test-Path .venv)) {
    $cmd = $py -split ' '
    & $cmd[0] @($cmd[1..($cmd.Length-1)]) -m venv .venv
}
& .\.venv\Scripts\python.exe -m pip install --upgrade pip --no-input -q
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt --no-input
if ($LASTEXITCODE -ne 0) { Write-Error 'pip install failed' }
if ($Optional) {
    # the features the app prompts for; installed BEFORE the freeze so
    # the lock honestly lists what the venv really holds the moment
    # setup ends
    & .\.venv\Scripts\python.exe -m pip install -r requirements-optional.txt --no-input
    if ($LASTEXITCODE -ne 0) { Write-Error 'optional pip install failed' }
}
& .\.venv\Scripts\python.exe -m pip freeze | Where-Object { $_ -match '^(opencv|numpy|onnxruntime|pystray|pillow|tomli|customtkinter|darkdetect|whircam)' } | Set-Content requirements.lock.txt

# 3. the weights (10.7 MB); the mirrors are tried in order and the first
#    that returns a file over 1 MB wins
if (-not (Get-Child models\*.onnx -ErrorAction SilentlyContinue)) {
    New-Item -ItemType Directory -Force models | Out-Null
    $urls = @(
        'https://huggingface.co/aaurelions/yolo11n.onnx/resolve/main/yolo11n.onnx',
        'https://huggingface.co/aaurelions/yolo11n.onnx/resolve/main/files/1024/yolo11n.onnx'
    )
    foreach ($url in $urls) {
        Write-Host "downloading $url ..."
        $start = Get-Date
        try {
            Invoke-WebRequest -Uri $url -OutFile models\yolo11n.onnx -UseBasicParsing -Timeout 120
            break
        } catch { Write-Host $_.Exception }
    }
    if (-not (Test-Path models\yolo11n.onnx)) { Write-Error "no mirror worked; drop yolo11n.onnx into models\" }
    Write-Host ("found models\yolo11n.onnx after {((Get-Date) - $start).TotalSeconds} s")
}

# 3b. sha256-pinned identity models (YuNet MIT, SFace Apache-2.0 upstream
#     label; opencv_zoo mirrors tried in order; gitignored models\*.onnx)
$identityModels = @(
    @{ File = 'face_detection_yunet_2023mar.onnx'; Size = 232589;
       Sha = '8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4';
       Urls = @('https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx',
                'https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx') },
    @{ File = 'face_recognition_sface_2021dec.onnx'; Size = 38696353;
       Sha = '0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79';
       Urls = @('https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx',
                'https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx') }
)
foreach ($m in $identityModels) {
    $out = Join-Path 'models' $m.File
    if ((Test-Path $out) -and ((Get-FileHash $out -Algorithm SHA256).Hash.ToLower() -eq $m.Sha)) {
        Write-Host "identity model pinned OK: $out"
        continue
    }
    $got = $false
    foreach ($url in $m.Urls) {
        Write-Host "downloading $url ..."
        try {
            Invoke-WebRequest -Uri $url -OutFile $out -UseBasicParsing -Timeout 120
            $hash = (Get-FileHash $out -Algorithm SHA256).Hash.ToLower()
            if ($hash -eq $m.Sha -and (Get-Item $out).Length -eq $m.Size) {
                $got = $true; break
            }
            Write-Host "hash mismatch for $out ($hash); removing"
            Remove-Item -Force $out -ErrorAction SilentlyContinue
        } catch { Write-Host $_.Exception }
    }
    if (-not $got) { Write-Error "identity model pin failed: $out" }
}

# 4. remember which interpreter this venv was built from (not portable by
#    itself; rerun this script after moving the repo)
@{ python = ($cmd -join ' '); venv = '.\.venv'; created = (Get-Date).ToString('o') } |
    ConvertTo-Json -Compress | Set-Content setup.json
Write-Host 'done; start with: .venv\Scripts\pythonw.exe -m panelboss'
