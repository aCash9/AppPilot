package dev.apppilot.helper;

import android.app.Instrumentation;
import android.accessibilityservice.AccessibilityServiceInfo;
import android.os.SystemClock;
import android.view.accessibility.AccessibilityWindowInfo;
import android.app.UiAutomation;
import android.content.Intent;
import android.os.Bundle;
import android.util.Base64;
import android.view.accessibility.AccessibilityNodeInfo;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/** One operation per instrumentation invocation; public platform APIs only. */
public final class QAInstrumentation extends Instrumentation {
    private static final class NoEditableFocus extends IllegalStateException {}
    private static final class TextActionRejected extends IllegalStateException {}
    private Bundle arguments;
    static volatile CountDownLatch clipboardDone;
    static volatile String clipboardResult;
    static volatile String clipboardError;

    @Override public void onCreate(Bundle value) {
        super.onCreate(value);
        arguments = value;
        start();
    }

    @Override public void onStart() {
        Bundle result = new Bundle();
        try {
            String operation = arguments.getString("operation", "");
            String payload = new String(Base64.decode(arguments.getString("payload", ""), Base64.DEFAULT), StandardCharsets.UTF_8);
            if (operation.equals("input.text") || operation.equals("input.fill")) {
                UiAutomation automation = getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES);
                AccessibilityServiceInfo info = automation.getServiceInfo();
                info.flags |= AccessibilityServiceInfo.FLAG_RETRIEVE_INTERACTIVE_WINDOWS;
                automation.setServiceInfo(info);
                AccessibilityNodeInfo field = null;
                long until = SystemClock.uptimeMillis() + 3000;
                while (field == null && SystemClock.uptimeMillis() < until) {
                    field = automation.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
                    if (field != null && !field.isEditable()) field = null;
                    if (field == null) {
                        for (AccessibilityWindowInfo window : automation.getWindows()) {
                            AccessibilityNodeInfo root = window.getRoot();
                            if (root == null) continue;
                            AccessibilityNodeInfo candidate = root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
                            if (candidate != null && candidate.isEditable()) { field = candidate; break; }
                        }
                    }
                    if (field == null) SystemClock.sleep(100);
                }
                if (field == null) throw new NoEditableFocus();
                if (field.isPassword()) throw new IllegalStateException("Password fields are intentionally unsupported by accessibility text replacement");
                String existing = field.isShowingHintText() || field.getText() == null ? "" : field.getText().toString();
                Bundle action = new Bundle();
                action.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE,
                        operation.equals("input.fill") ? payload : existing + payload);
                if (!field.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, action)) {
                    throw new TextActionRejected();
                }
                result.putString("data", "");
            } else if (operation.startsWith("ui.") || operation.equals("input.keys") || operation.equals("screen.screenshot")) {
                result.putString("data", PlatformActions.execute(getUiAutomation(), getTargetContext(), operation, new org.json.JSONObject(payload)));
            } else if (operation.equals("clipboard.get") || operation.equals("clipboard.set")) {
                clipboardResult = null;
                clipboardError = null;
                clipboardDone = new CountDownLatch(1);
                Intent intent = new Intent(getTargetContext(), ClipboardActivity.class);
                intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                intent.putExtra("operation", operation);
                intent.putExtra("payload", payload);
                startActivitySync(intent);
                if (!clipboardDone.await(10, TimeUnit.SECONDS)) throw new IllegalStateException("Clipboard helper did not acquire focus");
                if (clipboardError != null) throw new IllegalStateException(clipboardError);
                result.putString("data", clipboardResult == null ? "" : clipboardResult);
            } else {
                throw new IllegalArgumentException("Unknown helper operation");
            }
            result.putString("qa_status", "ok");
        } catch (SecurityException failure) {
            result.putString("qa_status", "error");
            result.putString("qa_error", "Explicit platform permission required");
        } catch (Exception failure) {
            result.putString("qa_status", "error");
            // Exclude exception messages: application text can be sensitive.
            result.putString("qa_error", failure.getClass().getSimpleName());
        }
        finish(0, result);
    }
}
