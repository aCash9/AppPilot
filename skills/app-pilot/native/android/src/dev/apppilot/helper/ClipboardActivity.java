package dev.apppilot.helper;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.os.Bundle;
import android.util.Base64;
import android.widget.TextView;
import java.nio.charset.StandardCharsets;

/** Temporarily owns input focus so clipboard access respects Android privacy rules. */
public final class ClipboardActivity extends Activity {
    private boolean performed;
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        TextView message = new TextView(this);
        message.setText("AppPilot clipboard operation");
        message.setPadding(32, 32, 32, 32);
        setContentView(message);
    }
    @Override public void onWindowFocusChanged(boolean focused) {
        super.onWindowFocusChanged(focused);
        if (!focused || performed) return;
        performed = true;
        try {
            ClipboardManager clipboard = (ClipboardManager) getSystemService(CLIPBOARD_SERVICE);
            if (clipboard == null) throw new IllegalStateException("Clipboard service unavailable");
            if ("clipboard.set".equals(getIntent().getStringExtra("operation"))) {
                clipboard.setPrimaryClip(ClipData.newPlainText("AppPilot", getIntent().getStringExtra("payload")));
                QAInstrumentation.clipboardResult = "";
            } else {
                ClipData clip = clipboard.getPrimaryClip();
                CharSequence value = clip == null || clip.getItemCount() == 0 ? "" : clip.getItemAt(0).coerceToText(this);
                QAInstrumentation.clipboardResult = Base64.encodeToString(value.toString().getBytes(StandardCharsets.UTF_8), Base64.NO_WRAP);
            }
        } catch (Exception failure) {
            QAInstrumentation.clipboardError = failure.getClass().getSimpleName();
        } finally {
            finishAndRemoveTask();
            QAInstrumentation.clipboardDone.countDown();
        }
    }
}
