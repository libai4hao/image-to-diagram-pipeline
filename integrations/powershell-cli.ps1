param(
    [Parameter(Mandatory = $true)][string]$GraphJson,
    [string]$OutputDir = ".\build\diagrams",
    [ValidateSet("canvas", "mermaid", "both")][string]$Format = "both"
)

# Suitable as a post-build step in an existing Windows PowerShell workflow.
$ErrorActionPreference = "Stop"
img2diagram render $GraphJson --format $Format --output-dir $OutputDir
if ($LASTEXITCODE -ne 0) {
    throw "img2diagram render failed with exit code $LASTEXITCODE"
}
