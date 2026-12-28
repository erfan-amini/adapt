// Home edits (ADAPT > My home). This block goes at the end of Code.gs in the
// Apps Script project of the "NSI Survey Data" sheet, and these four lines go in
// doPost, right after the line that handles action "auth" (the password is
// already checked there):
//
//     if (action === "saveHomeEdit") return handleSaveHomeEdit(body.data, body.location);
//     if (action === "readHomeEdits") return handleReadHomeEdits(body.ID, body.location);
//     if (action === "listHomeEdits") return handleReadHomeEdits(null, body.location);
//     if (action === "reviewHomeEdit") return handleReviewHomeEdit(body);
//
// Then Deploy > Manage deployments > edit > New version > Deploy (the URL stays
// the same). Installed 2026-12-28.
//
// Each community gets its own tab, HomeEdits_<location>, made on the first save.
// What an owner saved is never changed or deleted, and Surveys_<location> is not
// touched, so every earlier version and the original stay available. Only the last
// three columns are filled later: the project team's decision on that version
// (Developer > Data and settings > Home edits).

var HOME_EDIT_COLUMNS = ["version", "ID", "saved_at", "status", "occupancy_type", "number_of_stories",
  "foundation_type", "foundation_height", "ground_elevation", "structure_value", "content_value",
  "year_built", "area", "address", "note", "original", "review", "reviewed_at", "reviewer"];
var HOME_EDIT_NUMBERS = ["number_of_stories", "foundation_height", "ground_elevation", "structure_value",
  "content_value", "year_built", "area"];

var HOME_EDIT_LOCATIONS = VALID_LOCATIONS.concat(["gloucester"]);   // Gloucester has no survey tab

function homeEditLocation(input) {
  var loc = String(input || "").toLowerCase().replace(/[^a-z]/g, "");
  if (HOME_EDIT_LOCATIONS.indexOf(loc) === -1) throw new Error("Unknown location: " + input);
  return loc;
}

function getHomeEditsSheet(loc, create) {
  var book = SpreadsheetApp.getActiveSpreadsheet();
  var name = "HomeEdits_" + loc;
  var sheet = book.getSheetByName(name);
  if (!sheet && create) {
    sheet = book.insertSheet(name, book.getNumSheets());
    sheet.getRange(1, 1, 1, HOME_EDIT_COLUMNS.length).setValues([HOME_EDIT_COLUMNS]).setFontWeight("bold");
    sheet.setFrozenRows(1);
    // Plain text for everything that is not a number, so an address or a date stays as sent.
    for (var i = 0; i < HOME_EDIT_COLUMNS.length; i++) {
      var c = HOME_EDIT_COLUMNS[i];
      if (c !== "version" && HOME_EDIT_NUMBERS.indexOf(c) < 0)
        sheet.getRange(2, i + 1, sheet.getMaxRows() - 1, 1).setNumberFormat("@");
    }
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

function handleSaveHomeEdit(data, location) {
  var loc = homeEditLocation(location);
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
      if (c === "review" || c === "reviewed_at" || c === "reviewer") return "";   // the team's columns
      if (c === "original") return String(data[c] || "").charAt(0) === "{" ? String(data[c]).slice(0, 2000) : "";
      return homeEditText(data[c]);
    });
    sheet.appendRow(row);
    return jsonResponse({ ok: true, version: version });
  } finally {
    lock.releaseLock();
  }
}

// The versions of one home, or of every home when id is null.
function handleReadHomeEdits(id, location) {
  var loc = homeEditLocation(location);
  if (id !== null) id = String(id || "");
  var sheet = getHomeEditsSheet(loc, false);
  if (!sheet || sheet.getLastRow() < 2) return jsonResponse({ rows: [] });
  var all = sheet.getRange(1, 1, sheet.getLastRow(), HOME_EDIT_COLUMNS.length).getDisplayValues();
  var out = [];
  for (var r = 1; r < all.length; r++) {
    if (id !== null && all[r][1] !== id) continue;
    var o = {};
    for (var c = 0; c < all[0].length; c++) o[all[0][c]] = all[r][c];
    out.push(o);
  }
  return jsonResponse({ rows: out });
}

// The project team's decision on one version: approved, rejected or "" (taken back).
function handleReviewHomeEdit(body) {
  var loc = homeEditLocation(body.location);
  var id = String(body.ID || ""), version = String(body.version || ""), review = String(body.review || "");
  if (["approved", "rejected", ""].indexOf(review) === -1) return jsonResponse({ error: "Unknown decision" });
  var sheet = getHomeEditsSheet(loc, false);
  if (!sheet || sheet.getLastRow() < 2) return jsonResponse({ error: "No saved edits" });
  var keys = sheet.getRange(2, 1, sheet.getLastRow() - 1, 2).getDisplayValues();
  for (var r = 0; r < keys.length; r++) {
    if (keys[r][0] !== version || keys[r][1] !== id) continue;
    var col = HOME_EDIT_COLUMNS.indexOf("review") + 1;
    sheet.getRange(r + 2, col, 1, 3).setValues([[review, review ? homeEditText(body.reviewed_at) : "",
      review ? homeEditText(body.reviewer) : ""]]);
    return jsonResponse({ ok: true });
  }
  return jsonResponse({ error: "Version not found" });
}
