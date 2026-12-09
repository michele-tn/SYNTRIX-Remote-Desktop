[CmdletBinding()]
param(
 [ValidateSet('auto','stable','nightly')][string]$Channel='auto',
 [string]$Tag,[string]$Output,[switch]$Plan,[switch]$PrepareOnly,[switch]$Force,
 # -Auto: newest stable release -> rebase patch and bridge -> build -> verify -> stage in release/.
 [switch]$Auto,[switch]$Rebase,[switch]$AcceptCmSites,[switch]$StageRelease,
 # -NoBuildCache: compile from scratch instead of reusing the persistent Cargo build cache.
 [switch]$NoBuildCache
)
if($Auto){
 $Rebase=$true; $StageRelease=$true
 if(!$PSBoundParameters.ContainsKey('Channel')){$Channel='stable'}
}
$arguments=@{Channel=$Channel;Variant='public';Plan=$Plan;PrepareOnly=$PrepareOnly;Force=$Force;Rebase=$Rebase;AcceptCmSites=$AcceptCmSites;StageRelease=$StageRelease;NoBuildCache=$NoBuildCache}
if($Tag){$arguments.Tag=$Tag}
if($Output){$arguments.Output=$Output}
& (Join-Path $PSScriptRoot 'maintenance/Update-Syntrix.ps1') @arguments
exit $LASTEXITCODE
