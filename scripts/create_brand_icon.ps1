# Generate the original, manufacturer-neutral HACS icon.
Add-Type -AssemblyName System.Drawing

$destination = Join-Path $PSScriptRoot '..\custom_components\triple_solar_modbus_tls\brand\icon.png'
$directory = Split-Path -Parent $destination
New-Item -ItemType Directory -Force -Path $directory | Out-Null

$bitmap = [System.Drawing.Bitmap]::new(256, 256)
$graphics = [System.Drawing.Graphics]::FromImage($bitmap)
$graphics.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
$graphics.Clear([System.Drawing.Color]::Transparent)
$teal = [System.Drawing.Color]::FromArgb(24, 119, 112)
$orange = [System.Drawing.Color]::FromArgb(231, 145, 51)
$white = [System.Drawing.Color]::White
$background = [System.Drawing.SolidBrush]::new($teal)
$sun = [System.Drawing.SolidBrush]::new($orange)
$line = [System.Drawing.Pen]::new($white, 14)
$line.StartCap = [System.Drawing.Drawing2D.LineCap]::Round
$line.EndCap = [System.Drawing.Drawing2D.LineCap]::Round
try {
    $graphics.FillEllipse($background, 2, 2, 252, 252)
    $graphics.FillEllipse($sun, 96, 38, 64, 64)
    $graphics.DrawArc($line, 42, 92, 172, 110, 15, 150)
    $graphics.DrawArc($line, 42, 92, 172, 110, 195, 150)
    $graphics.DrawLine($line, 82, 156, 174, 156)
    $graphics.DrawLine($line, 96, 181, 160, 181)
    $bitmap.Save($destination, [System.Drawing.Imaging.ImageFormat]::Png)
} finally {
    $line.Dispose()
    $sun.Dispose()
    $background.Dispose()
    $graphics.Dispose()
    $bitmap.Dispose()
}
