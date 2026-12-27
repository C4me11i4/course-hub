param([string]$Unit,[string]$Target,[string]$Mode='exe')
$ErrorActionPreference='Stop'
$fx='C:\Windows\Microsoft.NET\Framework64\v4.0.30319'
$refs='C:\Program Files (x86)\Reference Assemblies\Microsoft\Framework\.NETFramework\v4.8'
$csc=(Get-ChildItem -LiteralPath 'C:\Program Files\dotnet\sdk' -Directory | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName+'\Roslyn\bincore\csc.dll'
$meta=(Get-ChildItem -LiteralPath 'C:\Program Files (x86)\Windows Kits\10\UnionMetadata' -Directory | Where-Object Name -Match '^10\.' | Sort-Object Name -Descending | Select-Object -First 1).FullName+'\Windows.winmd'
dotnet $csc /nologo /nostdlib /nowarn:1701 /optimize+ "/target:$Mode" "/out:$Target" "/r:$meta" "/r:$fx\System.Runtime.WindowsRuntime.dll" "/r:$refs\Facades\System.Runtime.InteropServices.WindowsRuntime.dll" "/r:$refs\Facades\System.Runtime.dll" "/r:$refs\System.dll" "/r:$refs\System.Web.Extensions.dll" "/r:$refs\System.Windows.Forms.dll" "/r:$refs\mscorlib.dll" "/r:$refs\System.Core.dll" "$Unit"
if($LASTEXITCODE -ne 0){throw 'Compiler failed'}
