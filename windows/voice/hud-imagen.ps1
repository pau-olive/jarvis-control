param([string]$Destino, [string]$Mini, [string]$Origen = "", [switch]$Pantalla)
Add-Type -AssemblyName System.Windows.Forms,System.Drawing
if ($Pantalla) {
  $b = [System.Windows.Forms.SystemInformation]::VirtualScreen
  $i = New-Object System.Drawing.Bitmap($b.Width, $b.Height)
  $gg = [System.Drawing.Graphics]::FromImage($i)
  $gg.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size)
  $gg.Dispose()
} elseif ($Origen -ne "") { $i = [System.Drawing.Image]::FromFile($Origen) }
else { $i = [System.Windows.Forms.Clipboard]::GetImage() }
if ($i -eq $null) { exit 2 }
function Guardar($img, $ruta, $max) {
  $an = $img.Width; $al = $img.Height
  if ($an -gt $max) { $al = [int]($al * $max / $an); $an = $max }
  if ($al -gt $max) { $an = [int]($an * $max / $al); $al = $max }
  if ($an -lt 1) { $an = 1 }
  if ($al -lt 1) { $al = 1 }
  $b = New-Object System.Drawing.Bitmap($an, $al)
  $g = [System.Drawing.Graphics]::FromImage($b)
  $g.InterpolationMode = 'HighQualityBicubic'
  $g.DrawImage($img, 0, 0, $an, $al)
  $b.Save($ruta, [System.Drawing.Imaging.ImageFormat]::Png)
  $g.Dispose(); $b.Dispose()
  Write-Output "$an,$al"
}
$nada = Guardar $i $Destino 1280
$mini = Guardar $i $Mini 220
$i.Dispose()
Write-Output $mini
