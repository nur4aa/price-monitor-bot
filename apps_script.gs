/**
 * «Мост» между ботом на GitHub и Google Таблицами.
 * Вставляется в таблицу «Цены конкурентов»: Расширения → Apps Script.
 *
 *   GET  ?key=…        → бот получает наш ассортимент (боевая таблица, B и E)
 *                        и ручные сопоставления с листа «Позиции конкурентов»
 *   POST {key, sheet…} → бот записывает свежие данные на листы этой таблицы
 *
 * Боевую таблицу скрипт только ЧИТАЕТ.
 */
const SECRET = 'ЗАМЕНИТЕ_НА_СЕКРЕТ';  // ключ из секрета GitHub SHEETS_KEY                         // тот же, что в секрете GitHub SHEETS_KEY
const MAIN_ID = '1JsJU3PU4qrNT0lWkOkVzsfr-dX6-5fYj3x45NdMhQhU'; // боевая «Ассортимент Optima Market | ТЕСТ связей по SKU»
const OWN_ID = '1_Cy75Sw0Rtpd7gAOqEhf1hdGYp5VnFEAtEey9-ScI1w';  // «Цены конкурентов» (опт)
const RETAIL_ID = '1ISN0jeN88t43wVOBk068imnNTRhTYRBpJEop_Bmbh7w'; // «Розница — Optima Market vs маркетплейсы»
const MAIN_SHEET = 'Конкурентный анализ';
const POSITIONS = 'Позиции конкурентов';
const MANUAL_COL = 9;   // столбец I на листе «Позиции конкурентов» — ручная привязка
const KEY_COL = 12;     // столбец L — технический ключ товара (канал|ключ)

function json_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

function doGet(e) {
  if (!e || e.parameter.key !== SECRET) return json_({ error: 'forbidden' });
  const main = SpreadsheetApp.openById(MAIN_ID).getSheetByName(MAIN_SHEET);
  const rate = Number(String(main.getRange('D1').getValue()).replace(',', '.')) || 88;
  const data = main.getRange(4, 1, main.getLastRow() - 3, 9).getDisplayValues();
  const ours = data.map((r, i) => ({
    row: i + 4, sku: r[0].trim(), name: r[1].trim(),
    price: Number(String(r[4]).replace(/[^\d.,]/g, '').replace(',', '.')) || null,
    sale: Number(String(r[8]).replace(/[^\d]/g, '')) || null,   // I «Optima Market» — продажная цена, сом
  })).filter(o => o.name);

  const overrides = {};
  const pos = SpreadsheetApp.openById(OWN_ID).getSheetByName(POSITIONS);
  if (pos && pos.getLastRow() > 1) {
    const vals = pos.getRange(2, 1, pos.getLastRow() - 1, KEY_COL).getDisplayValues();
    vals.forEach(r => {
      const manual = String(r[MANUAL_COL - 1]).trim();
      const key = String(r[KEY_COL - 1]).trim();
      if (manual && key) overrides[key] = manual;
    });
  }
  return json_({ rate, ours, overrides });
}

function doPost(e) {
  const req = JSON.parse(e.postData.contents);
  if (req.key !== SECRET) return json_({ error: 'forbidden' });
  // Переоценка: пишем ТОЛЬКО столбец E боевой и только если название в B совпало
  if (req.setE) {
    const main = SpreadsheetApp.openById(MAIN_ID).getSheetByName(MAIN_SHEET);
    const applied = [];
    req.setE.forEach(u => {
      const row = Number(u.row), val = Number(u.value);
      if (row < 4 || !(val > 0)) return;
      if (String(main.getRange(row, 2).getDisplayValue()).trim() !== String(u.name).trim()) return;
      main.getRange(row, 5).setValue(val).setBackground('#f6b26b');   // оранжевый = цену поменял бот
      applied.push(row);
    });
    return json_({ ok: true, applied });
  }
  const files = { own: SpreadsheetApp.openById(OWN_ID), retail: SpreadsheetApp.openById(RETAIL_ID) };
  (req.writes || []).forEach(w => {
    const ss = files[w.file || 'own'];
    let sh = ss.getSheetByName(w.sheet) || ss.insertSheet(w.sheet);
    if (w.append) {                         // дописать строки в конец (журнал)
      if (sh.getLastRow() === 0 && w.header) sh.appendRow(w.header);
      (w.values || []).forEach(r => sh.appendRow(r));
      return;
    }
    const start = w.startRow || 1;
    if (w.clear && sh.getLastRow() >= start) {
      sh.getRange(start, 1, sh.getLastRow() - start + 1, sh.getMaxColumns()).clearContent();
    }
    if (w.values && w.values.length) {
      const cols = Math.max.apply(null, w.values.map(r => r.length));
      const rect = w.values.map(r => r.concat(Array(cols - r.length).fill('')));
      const needRows = start + rect.length - 1;
      if (sh.getMaxRows() < needRows) sh.insertRowsAfter(sh.getMaxRows(), needRows - sh.getMaxRows());
      if (sh.getMaxColumns() < cols) sh.insertColumnsAfter(sh.getMaxColumns(), cols - sh.getMaxColumns());
      sh.getRange(start, w.col || 1, rect.length, cols).setValues(rect);
    }
  });
  return json_({ ok: true });
}
