/**
 * SkillDNA Tech AI Gmail HTTPS relay.
 *
 * Deploy as a Web app from the team.lcoding@gmail.com Google account:
 * - Execute as: Me
 * - Who has access: Anyone
 *
 * Before deployment, set Script property RELAY_SECRET to the same private
 * value configured as GMAIL_RELAY_SECRET on Render.
 */
function doPost(e) {
  try {
    var body = JSON.parse((e && e.postData && e.postData.contents) || "{}");
    var expectedSecret = PropertiesService.getScriptProperties().getProperty("RELAY_SECRET") || "";

    if (!expectedSecret || body.secret !== expectedSecret) {
      return jsonResponse({ ok: false, error: "unauthorized" }, 401);
    }
    if (!body.to || !body.subject || !body.text || !body.html) {
      return jsonResponse({ ok: false, error: "invalid_request" }, 400);
    }

    GmailApp.sendEmail(body.to, body.subject, body.text, {
      htmlBody: body.html,
      name: body.from_name || "Skill DNA Tech AI"
    });
    return jsonResponse({ ok: true }, 200);
  } catch (error) {
    console.error("Gmail relay failed: " + error.name);
    return jsonResponse({ ok: false, error: "send_failed" }, 500);
  }
}

function jsonResponse(payload, statusCode) {
  // Apps Script ContentService does not expose a custom HTTP status setter.
  // The backend validates the JSON ok flag; unauthorized and invalid requests
  // are still rejected safely even if Apps Script returns HTTP 200.
  return ContentService
    .createTextOutput(JSON.stringify(payload))
    .setMimeType(ContentService.MimeType.JSON);
}
