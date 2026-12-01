$ErrorActionPreference = 'Stop'
$installerPath = (Resolve-Path 'server-dist/Termo-server-setup.exe').Path
$installPath = Join-Path $env:ProgramFiles 'TermoServer'
$dataPath = Join-Path $env:ProgramData 'TermoCatalog'
$serviceTool = Join-Path $installPath 'resources\service\TermoService.exe'
$backend = Join-Path $installPath 'resources\backend\TermoBackend.exe'

function Wait-Health([string]$Url) {
  $until = (Get-Date).AddSeconds(90)
  while ((Get-Date) -lt $until) {
    try {
      $health = Invoke-RestMethod -Uri "$Url/api/health" -TimeoutSec 3
      if ($health.app -eq 'termo-catalog' -and $health.status -eq 'ok') { return }
    } catch { }
    Start-Sleep -Milliseconds 750
  }
  throw "Server health check failed at $Url"
}

try {
  $installer = Start-Process -FilePath $installerPath -ArgumentList '/S' -PassThru
  if (-not $installer.WaitForExit(180000)) { Stop-Process -Id $installer.Id -Force; throw 'Server installer timed out' }
  if ($installer.ExitCode -ne 0) { throw "Server installer exited with $($installer.ExitCode)" }
  if (-not (Test-Path $backend) -or -not (Test-Path $serviceTool)) { throw "Installed server files not found in $installPath" }
  $service = Get-CimInstance Win32_Service -Filter "Name='TermoCatalogServer'"
  if (-not $service -or $service.StartMode -ne 'Auto') { throw 'Windows service was not installed with automatic startup' }
  $configFile = Join-Path $dataPath 'server.json'
  $config = Get-Content $configFile -Raw -Encoding utf8 | ConvertFrom-Json
  if ($config.access_key.Length -lt 32 -or $config.backup_time -ne '02:00') { throw 'Server initial configuration is invalid' }
  $base = "http://127.0.0.1:$($config.port)"
  $headers = @{Authorization = "Bearer $($config.access_key)"}
  Wait-Health $base
  $summary = Invoke-RestMethod -Uri "$base/api/summary" -Headers $headers
  if ($summary.products -ne 486 -or $summary.manufacturers -ne 94) { throw 'Initial workbook data was not imported' }
  $body = @{name='Windows installer smoke test'; manufacturer_id=1; hs_code='000123'} | ConvertTo-Json -Compress
  $product = Invoke-RestMethod -Uri "$base/api/products" -Method Post -Headers $headers -ContentType 'application/json' -Body $body
  if ($product.hs_code -ne '000123') { throw 'Product was not saved correctly' }

  & $backend --backup-now
  if ($LASTEXITCODE -ne 0) { throw 'Manual backup failed' }
  $backup = Get-ChildItem (Join-Path $dataPath 'backups') -Filter 'termo-manual-*.sqlite3' | Select-Object -First 1
  if (-not $backup) { throw 'Manual backup file not found' }
  python -c "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); assert c.execute('pragma quick_check').fetchone()[0]=='ok'; assert c.execute('select count(*) from products where name=?',('Windows installer smoke test',)).fetchone()[0]==1" $backup.FullName
  if ($LASTEXITCODE -ne 0) { throw 'Backup contents were not valid' }

  Restart-Service -Name TermoCatalogServer
  Wait-Health $base
  $result = Invoke-RestMethod -Uri "$base/api/products?search=Windows%20installer%20smoke%20test" -Headers $headers
  if ($result.total -ne 1 -or $result.items[0].hs_code -ne '000123') { throw 'Product did not survive service restart' }

  $manager = Join-Path $installPath 'TermoServer.exe'
  if (-not (Test-Path $manager)) { throw 'Server manager executable not found' }
  $out = Join-Path $env:RUNNER_TEMP 'termo-server-manager-out.txt'
  $err = Join-Path $env:RUNNER_TEMP 'termo-server-manager-err.txt'
  $client = Start-Process -FilePath $manager -ArgumentList '--ci-smoke-test' -PassThru -RedirectStandardOutput $out -RedirectStandardError $err
  if (-not $client.WaitForExit(45000)) { Stop-Process -Id $client.Id -Force; throw 'Server manager smoke test timed out' }
  if ($client.ExitCode -ne 0) { $detail = Get-Content $err -Raw; throw "Server manager failed: $detail" }

  # Reinstall over a live service: settings, access key, data and backups must survive.
  $again = Start-Process -FilePath $installerPath -ArgumentList '/S' -PassThru
  if (-not $again.WaitForExit(180000)) { Stop-Process -Id $again.Id -Force; throw 'Server reinstall timed out' }
  if ($again.ExitCode -ne 0) { throw "Server reinstall failed with $($again.ExitCode)" }
  $afterReinstall = Get-Content $configFile -Raw -Encoding utf8 | ConvertFrom-Json
  if ($afterReinstall.access_key -ne $config.access_key) { throw 'Reinstall changed the access key' }
  Wait-Health $base
  $result = Invoke-RestMethod -Uri "$base/api/products?search=Windows%20installer%20smoke%20test" -Headers $headers
  if ($result.total -ne 1 -or -not (Test-Path $backup.FullName)) { throw 'Reinstall did not preserve database and backup' }

  $uninstaller = Get-ChildItem $installPath -Filter 'Uninstall*.exe' | Select-Object -First 1
  if (-not $uninstaller) { throw 'Server uninstaller not found' }
  # NSIS normally launches a temporary copy and its first process exits early.
  # Like electron-builder's own upgrade path, copy it out and set _?= so we wait
  # for the actual uninstaller and can check its real exit code.
  $uninstallCopy = Join-Path $env:RUNNER_TEMP 'termo-server-uninstall.exe'
  Copy-Item $uninstaller.FullName $uninstallCopy -Force
  $remove = Start-Process -FilePath $uninstallCopy -ArgumentList "/S _?=$installPath" -PassThru
  if (-not $remove.WaitForExit(90000)) { Stop-Process -Id $remove.Id -Force; throw 'Uninstall timed out' }
  if ($remove.ExitCode -ne 0) { throw "Uninstall failed with $($remove.ExitCode)" }
  if (Get-Service -Name TermoCatalogServer -ErrorAction SilentlyContinue) { throw 'Uninstall did not remove the service' }
  if (-not (Test-Path (Join-Path $dataPath 'catalog.sqlite3'))) { throw 'Uninstall must preserve server data' }
  if (-not (Test-Path $backup.FullName)) { throw 'Uninstall must preserve backups' }
  Write-Host 'Server install, service, API, backup, restart, GUI, reinstall and uninstall passed.'
}
catch {
  $detail = $_.Exception.Message
  $log = Join-Path $dataPath 'logs\server.log'
  if (Test-Path $log) { $detail += "`n" + ((Get-Content $log -Tail 20) -join "`n") }
  $detail = $detail.Replace('%', '%25').Replace("`r", '%0D').Replace("`n", '%0A')
  Write-Host "::error title=Windows server test::$detail"
  throw
}
finally {
  if ((Get-Service -Name TermoCatalogServer -ErrorAction SilentlyContinue) -and (Test-Path $serviceTool)) {
    & $serviceTool --remove
  }
}
