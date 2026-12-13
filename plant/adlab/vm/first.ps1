# First logon: fixed address, then remote management from the VM container and the jump server zone (10.90.70.0/24) only. (ASCII only: PowerShell 5.1 reads BOM-less files as ANSI)
$ErrorActionPreference = 'Stop'
Start-Transcript C:\adlab-first.log | Out-Null
$nic = Get-NetAdapter | Where-Object MacAddress -eq '@MAC@'
Rename-NetAdapter -Name $nic.Name -NewName 'LAN'
Set-NetIPInterface -InterfaceAlias LAN -Dhcp Disabled
New-NetIPAddress -InterfaceAlias LAN -IPAddress '@IP@' -PrefixLength 24 -DefaultGateway '@GW@' | Out-Null
Set-DnsClientServerAddress -InterfaceAlias LAN -ServerAddresses '@DNS@'
# the zone firewall has no route to the internet: prefer the temporary NAT card when it is there
Set-NetIPInterface -InterfaceAlias LAN -InterfaceMetric 500
Get-NetAdapterBinding -ComponentID ms_tcpip6 | Disable-NetAdapterBinding -ComponentID ms_tcpip6

Get-NetConnectionProfile | Set-NetConnectionProfile -NetworkCategory Private -ErrorAction SilentlyContinue
Enable-PSRemoting -Force -SkipNetworkProfileCheck | Out-Null
Get-NetFirewallRule -Name 'WINRM-HTTP-In-TCP*' | Set-NetFirewallRule -Enabled False
New-NetFirewallRule -Name ADLAB-WinRM -DisplayName 'ADLAB WinRM (management only)' -Direction Inbound -Protocol TCP -LocalPort 5985 `
  -RemoteAddress '@HOST@', '10.90.70.0/24' -Action Allow -Profile Any | Out-Null
# remote desktop: network level authentication, management only
Set-ItemProperty 'HKLM:\System\CurrentControlSet\Control\Terminal Server' fDenyTSConnections 0
Set-ItemProperty 'HKLM:\System\CurrentControlSet\Control\Terminal Server\WinStations\RDP-Tcp' UserAuthentication 1
New-NetFirewallRule -Name ADLAB-RDP -DisplayName 'ADLAB RDP (management only)' -Direction Inbound -Protocol TCP -LocalPort 3389 `
  -RemoteAddress '@HOST@', '10.90.70.0/24' -Action Allow -Profile Any | Out-Null
# the answer file copies keep the password: remove them
Remove-Item C:\Windows\Panther\unattend.xml, C:\Windows\Panther\Unattend\unattend.xml -Force -ErrorAction SilentlyContinue
powercfg /h off
powercfg /change monitor-timeout-ac 0
Set-Content C:\adlab-ready.txt (Get-Date -Format s)
Stop-Transcript | Out-Null
