package dev.apppilot.helper;

import android.accessibilityservice.AccessibilityServiceInfo;
import android.app.UiAutomation;
import android.os.SystemClock;
import android.view.accessibility.AccessibilityNodeInfo;
import org.json.JSONObject;

/** Resolve exact selectors in the active application and dispatch at most one accessibility click. */
final class Transition {
    private static final class Selector {
        final boolean identifier;
        final String value;
        Selector(JSONObject selector) throws Exception {
            identifier = selector.has("identifier");
            Object raw = selector.get(identifier ? "identifier" : "text");
            if (selector.length() != 1 || !(raw instanceof String) || ((String) raw).trim().isEmpty() || ((String) raw).length() > 256)
                throw new IllegalArgumentException("Invalid exact selector");
            value = (String) raw;
        }
        boolean matches(AccessibilityNodeInfo node) {
            if (identifier) return value.equals(node.getViewIdResourceName());
            CharSequence text = node.getText(), description = node.getContentDescription();
            return (text != null && value.contentEquals(text)) ||
                    (description != null && value.contentEquals(description));
        }
    }

    private static final class Scan {
        final String app;
        final Selector start, target, expected;
        final long deadline;
        int starts, targets, destinations, visited;
        AccessibilityNodeInfo selected;
        String error;

        Scan(UiAutomation ui, String app, Selector start, Selector target, Selector expected, long deadline) {
            this.app = app;
            this.start = start;
            this.target = target;
            this.expected = expected;
            this.deadline = deadline;
            AccessibilityNodeInfo root = ui.getRootInActiveWindow();
            if (root == null) { error = "hierarchy_unavailable"; return; }
            try {
                if (!app.equals(String.valueOf(root.getPackageName()))) error = "app_not_active";
                else visit(root, 0);
            } finally { root.recycle(); }
        }

        void visit(AccessibilityNodeInfo node, int depth) {
            if (++visited > 4096 || depth > 64 || SystemClock.uptimeMillis() >= deadline) {
                error = "inspection_incomplete";
                return;
            }
            if (app.equals(String.valueOf(node.getPackageName())) && node.isVisibleToUser()) {
                if (start != null && start.matches(node)) starts++;
                if (expected.matches(node)) destinations++;
                if (target != null && target.matches(node)) {
                    targets++;
                    if (selected == null) selected = AccessibilityNodeInfo.obtain(node);
                }
            }
            int count = node.getChildCount();
            for (int i = 0; error == null && i < count; i++) {
                AccessibilityNodeInfo child = node.getChild(i);
                if (child == null) { error = "inspection_incomplete"; return; }
                try { visit(child, depth + 1); }
                finally { child.recycle(); }
            }
        }
    }

    private static JSONObject result(String action, String reason, Scan scan) throws Exception {
        JSONObject result = new JSONObject();
        result.put("verified", reason.equals("expected_visible"));
        result.put("action", action);
        result.put("reason", reason);
        result.put("inspected", scan.visited);
        result.put("expected_matches", scan.destinations);
        if (scan.start != null) result.put("start_matches", scan.starts);
        if (scan.target != null) result.put("target_matches", scan.targets);
        return result;
    }

    static JSONObject execute(UiAutomation ui, JSONObject args) throws Exception {
        String app = args.getString("app");
        if (app.isEmpty()) throw new IllegalArgumentException("Missing app");
        Selector start = new Selector(args.getJSONObject("start"));
        Selector target = new Selector(args.getJSONObject("target"));
        Selector expected = new Selector(args.getJSONObject("expected"));
        int timeout = args.getInt("timeout_ms");
        if (timeout < 1 || timeout > 120000) throw new IllegalArgumentException("Invalid timeout");
        AccessibilityServiceInfo info = ui.getServiceInfo();
        info.flags |= AccessibilityServiceInfo.FLAG_REPORT_VIEW_IDS;
        ui.setServiceInfo(info);
        long beforeDeadline = SystemClock.uptimeMillis() + 5000;
        Scan before = new Scan(ui, app, start, target, expected, beforeDeadline);
        try {
            String reason = before.error;
            if (reason == null && before.starts != 1) reason = "start_not_unique_or_missing";
            if (reason == null && before.destinations != 0) reason = "expected_already_visible";
            if (reason == null && before.targets != 1) reason = "target_not_unique_or_missing";
            if (reason != null) return result("not_attempted", reason, before);
            AccessibilityNodeInfo node = before.selected;
            if (!node.refresh() || !app.equals(String.valueOf(node.getPackageName())) ||
                    !target.matches(node) || !node.isVisibleToUser() || !node.isEnabled() || !node.isClickable())
                return result("not_attempted", "target_not_actionable", before);
            if (SystemClock.uptimeMillis() >= beforeDeadline)
                return result("not_attempted", "inspection_incomplete", before);
            if (!node.performAction(AccessibilityNodeInfo.ACTION_CLICK))
                return result("unknown", "click_rejected", before);
        } finally { if (before.selected != null) before.selected.recycle(); }

        long until = SystemClock.uptimeMillis() + timeout;
        Scan after;
        do {
            after = new Scan(ui, app, null, null, expected, until);
            long remaining = until - SystemClock.uptimeMillis();
            if (remaining <= 0) break;
            if (after.error == null && after.destinations == 1)
                return result("tapped", "expected_visible", after);
            SystemClock.sleep(Math.min(remaining, 150));
        } while (SystemClock.uptimeMillis() < until);
        return result("tapped", after.error == null ? "expected_not_unique_or_missing" : after.error, after);
    }
}
