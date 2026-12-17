$ErrorActionPreference = 'Stop'
$vendor = Join-Path $PSScriptRoot '../frontend/vendor'
New-Item -ItemType Directory -Path $vendor -Force | Out-Null
$assets = @{
    'vue.js' = 'vue@3.5.30/dist/vue.global.prod.js'
    'router.js' = 'vue-router@4.6.4/dist/vue-router.global.prod.js'
    'element.js' = 'element-plus@2.13.3/dist/index.full.min.js'
    'element.css' = 'element-plus@2.13.3/dist/index.css'
    'echarts.js' = 'echarts@5.6.0/dist/echarts.min.js'
    'axios.js' = 'axios@1.13.6/dist/axios.min.js'
}
foreach ($asset in $assets.Keys) {
    curl.exe --fail --location --silent --show-error "https://cdn.jsdelivr.net/npm/$($assets[$asset])" --output (Join-Path $vendor $asset)
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
}
