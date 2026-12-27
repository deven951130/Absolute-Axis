# Chart.js 4.4.1（MIT）

- 來源：npm `chart.js@4.4.1` 的 `dist/chart.umd.js`，未修改。官方專案：https://github.com/chartjs/Chart.js
- 套件 tarball 的 sha512 已與 npm registry 的 `dist.integrity` 比對相符：
  `sha512-C74QN1bxwV1v2PEujhmKjOZ7iUM4w6BWs23Md/6aOZZSlwMzeCIDGuZay++rBgChYru7/+QFeoQW0fQoP534Dg==`
- 抽出的 `dist/chart.umd.js` 本身 sha512：
  `sha512-ZwR1/gSZM3ai6vCdI+LVF1zSq/5HznD3ZSTk7kajkaj4D292NLuduDCO1c/NT8Id+jE58KYLKT7hXnbtryGmMg==`
- 用途：`static/js/dashboard.js` 的實時數據圖表（`static/components/views/metrics.html`）。檔案沒載入時圖表不顯示，頁面其餘功能照常可用。
- 之前從 jsDelivr（`chart.umd.min.js`）載入，改為自帶以移除第三方相依與供應鏈風險（比照 `static/vendor/motion/`）。
