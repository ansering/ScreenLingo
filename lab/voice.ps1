# Generate local speech directly to WAV files. No output to the sound device.
$ErrorActionPreference = 'Stop'
$out = New-Item -ItemType Directory -Force (Join-Path $PSScriptRoot '..\.lab\speech')
$voice = New-Object -ComObject SAPI.SpVoice
$voice.Voice = $voice.GetVoices('Name=Microsoft Zira Desktop').Item(0)
$voice.Rate = 1
$i = 0
foreach ($line in (Get-Content -Encoding UTF8 (Join-Path $PSScriptRoot 'lines.txt'))) {
    if ($line -ne '-') {
        $file = New-Object -ComObject SAPI.SpFileStream
        $file.Format.Type = 18 # 16 kHz, 16-bit, mono
        $file.Open((Join-Path $out.FullName "$i.wav"), 3)
        $voice.AudioOutputStream = $file
        [void]$voice.Speak($line, 0)
        $file.Close()
    }
    $i++
}
Write-Output $voice.Voice.GetDescription()
