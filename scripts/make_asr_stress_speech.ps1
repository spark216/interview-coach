param(
    [Parameter(Mandatory = $true)][string]$OutputDir,
    [Parameter(Mandatory = $true)][string]$Config,
    [ValidateSet('Zira', 'David')][string]$EnglishVoice = 'Zira',
    [ValidateSet('Huihui', 'Kangkang', 'Yaoyao')][string]$ChineseVoice = 'Huihui'
)
$ErrorActionPreference = 'Stop'
$target = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputDir)
if (Test-Path -LiteralPath $target) { throw 'Output directory must be new.' }
$null = New-Item -ItemType Directory -Path $target
$spec = Get-Content -LiteralPath $Config -Raw -Encoding UTF8 | ConvertFrom-Json
$speaker = New-Object -ComObject SAPI.SpVoice
$zh = New-Object -ComObject SAPI.SpObjectToken
$zh.SetId("HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices\Tokens\MSTTS_V110_zhCN_${ChineseVoice}M", '', $false)
$en = New-Object -ComObject SAPI.SpObjectToken
$en.SetId("HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\Voices\Tokens\TTS_MS_EN-US_$($EnglishVoice.ToUpperInvariant())_11.0", '', $false)
$records = @()
foreach ($item in $spec.items) {
    if ($item.id -notmatch '^[A-Za-z0-9_-]{1,96}$') { throw 'Invalid synthetic case identifier' }
    $stream = New-Object -ComObject SAPI.SpFileStream
    $stream.Format.Type = 18 # SAPI 16 kHz, 16-bit, mono
    $path = Join-Path $target ($item.id + '.wav')
    try {
        $stream.Open($path, 3, $false)
        $speaker.AudioOutputStream = $stream
        $speaker.Rate = 0
        $speaker.Volume = 100
        if ($item.parts) {
            foreach ($part in $item.parts) {
                $speaker.Voice = $(if ($part[0] -eq 'en') { $en } else { $zh })
                $null = $speaker.Speak([string]$part[1], 16)
            }
        } else {
            $speaker.Voice = $(if ($item.language -eq 'en') { $en } else { $zh })
            $null = $speaker.Speak([string]$item.text, 16)
        }
    } finally {
        $stream.Close()
    }
    $records += [ordered]@{
        id = $item.id; language = $item.language; reference = $item.text
        file = ($item.id + '.wav'); sha256 = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLower()
        reference_quality = 'synthetic_prompt_unreviewed'; split = 'synthetic_dev'
        engine = 'Windows preinstalled SAPI'; voices = [ordered]@{en=$EnglishVoice; zh=$ChineseVoice}
        mixed_voice_splicing = [bool]$item.parts
    }
}
$manifest = ($records | ForEach-Object { $_ | ConvertTo-Json -Compress -Depth 8 }) -join "`n"
[IO.File]::WriteAllText((Join-Path $target 'source.jsonl'), $manifest + "`n", [Text.UTF8Encoding]::new($false))
Write-Output "Created $($records.Count) synthetic recordings in $target"
