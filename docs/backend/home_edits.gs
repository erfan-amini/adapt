// Home edits (ADAPT > My home). Add this block at the end of Code.gs in the
// Apps Script project of the "NSI Survey Data" sheet, and add these two lines
// in doPost, right after the line that handles action "read":
//
//     if (action === "saveHomeEdit") return handleSaveHomeEdit(body.data, loc);
//     if (action === "readHomeEdits") return handleReadHomeEdits(body.ID, loc);
//
// Then Deploy > Manage deployments > edit > New version > Deploy (the URL stays
// the same). doPost already checks the project password before any action.
//
// Each community gets its own tab, HomeEdits_<location>, made on the first save.
// Rows are only added, never changed or deleted, and Surveys_<location> is not
// touched, so every earlier version and the original stay available.

var HOME_EDIT_COLUMNS = ["version", "ID", "saved_at", "status", "occupancy_type", "number_of_stories",
  "foundation_type", "foundation_height", "ground_elevation", "structure_value", "content_value",
  "year_built", "area", "address", "note", "original"];
var HOME_EDIT_NUMBERS = ["number_of_stories", "foundation_height", "ground_elevation", "structure_value",
  "content_value", "year_built", "area"];

function getHomeEditsSheet(loc, create) {
  var book = getSurveySheet(loc).getParent();
  var name = "HomeEdits_" + loc;
  var sheet = book.getSheetByName(name);
  if (!sheet && create) {
    sheet = book.insertSheet(name, book.getNumSheets());
    sheet.getRange(1, 1, 1, HOME_EDIT_COLUMNS.length).setValues([HOME_EDIT_COLUMNS]).setFontWeight("bold");
    sheet.setFrozenRows(1);
  }
  return sheet;
}

// Text typed by a resident must never become a sheet formula.
function homeEditText(v) {
  return String(v == null ? "" : v).replace(/^[\s=+\-@]+/, "").slice(0, 2000);
}

function homeEditNumber(v) {
  if (v === "" || v == null) return "";
  var n = Number(v);
  return isFinite(n) ? n : "";
}

function handleSaveHomeEdit(data, loc) {
  data = data || {};
  var id = homeEditText(data.ID);
  if (!/^\d+$/.test(id)) return jsonResponse({ error: "Missing building ID" });
  var lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    var sheet = getHomeEditsSheet(loc, true);
    var last = sheet.getLastRow();
    var ids = last > 1 ? sheet.getRange(2, 2, last - 1, 1).getValues() : [];
    var version = 1;
    for (var i = 0; i < ids.length; i++) if (String(ids[i][0]) === id) version++;
    var row = HOME_EDIT_COLUMNS.map(function (c) {
      if (c === "version") return version;
      if (c === "ID") return id;
      if (HOME_EDIT_NUMBERS.indexOf(c) >= 0) return homeEditNumber(data[c]);
      if (c === "original") return String(data[c] || "").charAt(0) === "{" ? String(data[c]).slice(0, 2000) : "";
      return homeEditText(data[c]);
    });
    sheet.appendRow(row);
    return jsonResponse({ ok: true, version: version });
  } finally {
    lock.releaseLock();
  }
}

function handleReadHomeEdits(id, loc) {
  id = String(id || "");
  var sheet = getHomeEditsSheet(loc, false);
  if (!sheet || sheet.getLastRow() < 2) return jsonResponse({ rows: [] });
  var all = sheet.getRange(1, 1, sheet.getLastRow(), HOME_EDIT_COLUMNS.length).getDisplayValues();
  var out = [];
  for (var r = 1; r < all.length; r++) {
    if (all[r][1] !== id) continue;
    var o = {};
    for (var c = 0; c < all[0].length; c++) o[all[0][c]] = all[r][c];
    out.push(o);
  }
  return jsonResponse({ rows: out });
}
