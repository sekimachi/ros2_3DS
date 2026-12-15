$ErrorActionPreference = 'Stop'
try {
  if (-not (Get-NetFirewallRule -DisplayName 'ros2_phone_3ds' -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -DisplayName 'ros2_phone_3ds' -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8000 -Profile Any | Out-Null
  }
  if (Get-Command New-NetFirewallHyperVRule -ErrorAction SilentlyContinue) {
    $vm = '{40E0AC32-46A5-438A-A0B2-2B479E8F2E90}'
    if (-not (Get-NetFirewallHyperVRule -VMCreatorId $vm -DisplayName 'ros2_phone_3ds' -ErrorAction SilentlyContinue)) {
      New-NetFirewallHyperVRule -DisplayName 'ros2_phone_3ds' -Direction Inbound -VMCreatorId $vm -Protocol TCP -LocalPorts 8000 | Out-Null
    }
  }
} catch {
  Write-Host "ERROR: $($_.Exception.Message)"
  exit 1
}
