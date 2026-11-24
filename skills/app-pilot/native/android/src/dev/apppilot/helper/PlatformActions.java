package dev.apppilot.helper;

import android.app.UiAutomation;
import android.content.Context;
import android.graphics.Bitmap;
import android.os.SystemClock;
import android.view.InputDevice;
import android.view.KeyCharacterMap;
import android.view.KeyEvent;
import android.view.MotionEvent;
import java.io.File;
import java.io.FileOutputStream;
import java.util.Locale;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import org.json.JSONArray;
import org.json.JSONObject;

/** Original small public-platform operations, one bounded invocation at a time. */
final class PlatformActions {
    private static void point(UiAutomation ui, long down, int action, float x, float y) {
        MotionEvent event = MotionEvent.obtain(down, SystemClock.uptimeMillis(), action, x, y, 0);
        event.setSource(InputDevice.SOURCE_TOUCHSCREEN);
        try { if (!ui.injectInputEvent(event, false)) throw new IllegalStateException("Touch rejected"); }
        finally { event.recycle(); }
    }
    private static int duration(JSONObject args, String key, int fallback) {
        int value = args.optInt(key, fallback);
        if (value < 0 || value > 60000) throw new IllegalArgumentException("Invalid duration");
        return value;
    }
    private static void tap(UiAutomation ui, float x, float y) {
        long down = SystemClock.uptimeMillis();
        point(ui, down, MotionEvent.ACTION_DOWN, x, y);
        SystemClock.sleep(40);
        point(ui, down, MotionEvent.ACTION_UP, x, y);
    }
    static String execute(UiAutomation ui, Context context, String operation, JSONObject args) throws Exception {
        if (operation.equals("ui.transition")) return Transition.execute(ui, args).toString();
        if (operation.equals("ui.double_tap")) {
            float x = (float) args.getDouble("x"), y = (float) args.getDouble("y");
            tap(ui, x, y); SystemClock.sleep(80); tap(ui, x, y);
            return "";
        }
        if (operation.equals("ui.drag")) {
            float x1 = (float) args.getDouble("x1"), y1 = (float) args.getDouble("y1");
            float x2 = (float) args.getDouble("x2"), y2 = (float) args.getDouble("y2");
            int hold = duration(args, "hold_ms", 500), move = duration(args, "duration_ms", 500);
            long down = SystemClock.uptimeMillis();
            point(ui, down, MotionEvent.ACTION_DOWN, x1, y1);
            try {
                SystemClock.sleep(hold);
                long start = SystemClock.uptimeMillis();
                int steps = Math.max(1, move / 16);
                for (int i = 1; i <= steps; i++) {
                    long at = start + (long) move * i / steps;
                    SystemClock.sleep(Math.max(0, at - SystemClock.uptimeMillis()));
                    float fraction = (float) i / steps;
                    point(ui, down, MotionEvent.ACTION_MOVE, x1 + (x2 - x1) * fraction, y1 + (y2 - y1) * fraction);
                }
                point(ui, down, MotionEvent.ACTION_UP, x2, y2);
            } catch (RuntimeException failure) {
                point(ui, down, MotionEvent.ACTION_CANCEL, x1, y1); throw failure;
            }
            return "";
        }
        if (operation.equals("ui.gesture")) { gesture(ui, args.getJSONArray("actions")); return ""; }
        if (operation.equals("ui.pinch")) { pinch(ui, args); return ""; }
        if (operation.equals("input.keys")) { keys(ui, args); return ""; }
        if (operation.equals("screen.screenshot")) return screenshot(ui, context, args);
        throw new IllegalArgumentException("Unknown platform operation");
    }
    // Each action updates one pointer while the remaining pointers stay down.
    // Preflight the complete program before emitting any event.
    private static void gesture(UiAutomation ui, JSONArray actions) throws Exception {
        if (actions.length() < 1 || actions.length() > 1000) throw new IllegalArgumentException("Gesture requires 1..1000 actions");
        Set<Integer> downPointers = new HashSet<>(); long total = 0;
        for (int i = 0; i < actions.length(); i++) {
            JSONObject action = actions.getJSONObject(i);
            String type = action.getString("type"); int pointer = action.optInt("pointer", 0);
            if (pointer < 0 || pointer > 9) throw new IllegalArgumentException("Pointer ID must be 0..9");
            int duration = actionDuration(action); total += duration;
            if (total > 60000) throw new IllegalArgumentException("Gesture duration exceeds 60s");
            if (type.equals("press") || type.equals("down")) {
                if (!downPointers.add(pointer)) throw new IllegalArgumentException("Pointer already down");
            } else if (type.equals("release") || type.equals("up")) {
                if (!downPointers.remove(pointer)) throw new IllegalArgumentException("Pointer not down");
            } else if (type.equals("move")) {
                if (!downPointers.contains(pointer)) throw new IllegalArgumentException("Pointer not down");
            } else if (!type.equals("wait")) throw new IllegalArgumentException("Unknown gesture action");
            if (type.equals("press") || type.equals("down") || type.equals("move")) {
                double x = action.getDouble("x"), y = action.getDouble("y");
                if (!Double.isFinite(x) || !Double.isFinite(y) || x < 0 || y < 0 || x > 100000 || y > 100000) throw new IllegalArgumentException("Invalid touch coordinate");
            }
        }
        if (!downPointers.isEmpty()) throw new IllegalArgumentException("Gesture must release all pointers");
        Map<Integer, float[]> points = new HashMap<>(); long downTime = 0;
        try {
            for (int i = 0; i < actions.length(); i++) {
                JSONObject action = actions.getJSONObject(i); String type = action.getString("type");
                int pointer = action.optInt("pointer", 0), duration = actionDuration(action);
                if (type.equals("wait")) { SystemClock.sleep(duration); continue; }
                if (type.equals("press") || type.equals("down")) {
                    if (points.isEmpty()) downTime = SystemClock.uptimeMillis();
                    points.put(pointer, new float[]{(float) action.getDouble("x"), (float) action.getDouble("y")});
                    ArrayList<Integer> order = new ArrayList<>(points.keySet()); Collections.sort(order);
                    int code = points.size() == 1 ? MotionEvent.ACTION_DOWN : MotionEvent.ACTION_POINTER_DOWN | (order.indexOf(pointer) << MotionEvent.ACTION_POINTER_INDEX_SHIFT);
                    pointerEvent(ui, downTime, code, points); SystemClock.sleep(duration);
                } else if (type.equals("move")) {
                    float[] origin = points.get(pointer); float x = origin[0], y = origin[1];
                    float targetX = (float) action.getDouble("x"), targetY = (float) action.getDouble("y");
                    int steps = Math.max(1, duration / 16); long begin = SystemClock.uptimeMillis();
                    for (int step = 1; step <= steps; step++) {
                        SystemClock.sleep(Math.max(0, begin + (long) duration * step / steps - SystemClock.uptimeMillis()));
                        points.put(pointer, new float[]{x + (targetX - x) * step / steps, y + (targetY - y) * step / steps});
                        pointerEvent(ui, downTime, MotionEvent.ACTION_MOVE, points);
                    }
                } else {
                    ArrayList<Integer> order = new ArrayList<>(points.keySet()); Collections.sort(order);
                    int code = points.size() == 1 ? MotionEvent.ACTION_UP : MotionEvent.ACTION_POINTER_UP | (order.indexOf(pointer) << MotionEvent.ACTION_POINTER_INDEX_SHIFT);
                    pointerEvent(ui, downTime, code, points); points.remove(pointer); SystemClock.sleep(duration);
                }
            }
        } finally {
            if (!points.isEmpty()) pointerEvent(ui, downTime, MotionEvent.ACTION_CANCEL, points);
        }
    }
    private static int actionDuration(JSONObject action) {
        double milliseconds = action.has("duration_ms") ? action.optDouble("duration_ms", 0) : action.optDouble("duration", 0) * 1000;
        if (!Double.isFinite(milliseconds) || milliseconds < 0 || milliseconds > 10000) throw new IllegalArgumentException("Action duration must be 0..10000ms");
        return (int) Math.round(milliseconds);
    }
    private static void pointerEvent(UiAutomation ui, long down, int action, Map<Integer, float[]> points) {
        ArrayList<Integer> order = new ArrayList<>(points.keySet()); Collections.sort(order);
        MotionEvent.PointerProperties[] properties = new MotionEvent.PointerProperties[order.size()];
        MotionEvent.PointerCoords[] coordinates = new MotionEvent.PointerCoords[order.size()];
        for (int i = 0; i < order.size(); i++) {
            properties[i] = new MotionEvent.PointerProperties(); properties[i].id = order.get(i); properties[i].toolType = MotionEvent.TOOL_TYPE_FINGER;
            coordinates[i] = new MotionEvent.PointerCoords(); float[] point = points.get(order.get(i));
            coordinates[i].x = point[0]; coordinates[i].y = point[1]; coordinates[i].pressure = 1; coordinates[i].size = 1;
        }
        MotionEvent event = MotionEvent.obtain(down, SystemClock.uptimeMillis(), action, order.size(), properties, coordinates, 0, 0, 1, 1, 0, 0, InputDevice.SOURCE_TOUCHSCREEN, 0);
        try { if (!ui.injectInputEvent(event, false)) throw new IllegalStateException("Gesture event rejected"); }
        finally { event.recycle(); }
    }
    private static void multi(UiAutomation ui, long down, int action, int count, float x, float y, float radius) {
        MotionEvent.PointerProperties[] properties = new MotionEvent.PointerProperties[count];
        MotionEvent.PointerCoords[] coordinates = new MotionEvent.PointerCoords[count];
        for (int i = 0; i < count; i++) {
            properties[i] = new MotionEvent.PointerProperties(); properties[i].id = i;
            properties[i].toolType = MotionEvent.TOOL_TYPE_FINGER;
            coordinates[i] = new MotionEvent.PointerCoords();
            coordinates[i].x = x + (i == 0 ? -radius : radius); coordinates[i].y = y;
            coordinates[i].pressure = 1; coordinates[i].size = 1;
        }
        MotionEvent event = MotionEvent.obtain(down, SystemClock.uptimeMillis(), action, count, properties, coordinates,
                0, 0, 1, 1, 0, 0, InputDevice.SOURCE_TOUCHSCREEN, 0);
        try { if (!ui.injectInputEvent(event, false)) throw new IllegalStateException("Multitouch rejected"); }
        finally { event.recycle(); }
    }
    private static void pinch(UiAutomation ui, JSONObject args) throws Exception {
        float x = (float) args.getDouble("x"), y = (float) args.getDouble("y");
        float distance = (float) args.optDouble("distance", 100);
        if (distance <= 0 || distance >= x) throw new IllegalArgumentException("Pinch distance exceeds center bounds");
        String direction = args.optString("direction", "out");
        if (!direction.equals("in") && !direction.equals("out")) throw new IllegalArgumentException("Pinch direction must be in or out");
        float start = direction.equals("out") ? 10 : distance;
        float end = direction.equals("out") ? distance : 10;
        int duration = duration(args, "duration_ms", 400);
        long down = SystemClock.uptimeMillis();
        multi(ui, down, MotionEvent.ACTION_DOWN, 1, x, y, start);
        try {
            multi(ui, down, MotionEvent.ACTION_POINTER_DOWN | (1 << MotionEvent.ACTION_POINTER_INDEX_SHIFT), 2, x, y, start);
            long begin = SystemClock.uptimeMillis();
            int steps = Math.max(1, duration / 16);
            for (int i = 1; i <= steps; i++) {
                SystemClock.sleep(Math.max(0, begin + (long) duration * i / steps - SystemClock.uptimeMillis()));
                multi(ui, down, MotionEvent.ACTION_MOVE, 2, x, y, start + (end - start) * i / steps);
            }
            multi(ui, down, MotionEvent.ACTION_POINTER_UP | (1 << MotionEvent.ACTION_POINTER_INDEX_SHIFT), 2, x, y, end);
            multi(ui, down, MotionEvent.ACTION_UP, 1, x, y, end);
        } catch (RuntimeException failure) {
            multi(ui, down, MotionEvent.ACTION_CANCEL, 2, x, y, start); throw failure;
        }
    }
    private static void keys(UiAutomation ui, JSONObject args) throws Exception {
        Object value = args.get("keys");
        String[] names;
        if (value instanceof JSONArray) {
            JSONArray list = (JSONArray) value; names = new String[list.length()];
            for (int i = 0; i < names.length; i++) names[i] = list.getString(i);
        } else { names = value.toString().split("\\+"); }
        if (names.length < 1 || names.length > 8) throw new IllegalArgumentException("Keys must contain 1..8 chord members");
        int[] codes = new int[names.length]; int modifiers = 0;
        for (int i = 0; i < names.length; i++) {
            String key = names[i].trim().toUpperCase(Locale.ROOT);
            if (key.equals("CTRL") || key.equals("CONTROL")) { key = "CTRL_LEFT"; modifiers |= KeyEvent.META_CTRL_ON; }
            else if (key.equals("SHIFT")) { key = "SHIFT_LEFT"; modifiers |= KeyEvent.META_SHIFT_ON; }
            else if (key.equals("ALT")) { key = "ALT_LEFT"; modifiers |= KeyEvent.META_ALT_ON; }
            else if (key.equals("META") || key.equals("CMD")) { key = "META_LEFT"; modifiers |= KeyEvent.META_META_ON; }
            codes[i] = KeyEvent.keyCodeFromString(key.startsWith("KEYCODE_") ? key : "KEYCODE_" + key);
            if (codes[i] == KeyEvent.KEYCODE_UNKNOWN) throw new IllegalArgumentException("Unknown chord key");
        }
        long down = SystemClock.uptimeMillis(); int pressed = 0;
        try {
            for (; pressed < codes.length; pressed++) {
                KeyEvent event = new KeyEvent(down, SystemClock.uptimeMillis(), KeyEvent.ACTION_DOWN, codes[pressed], 0,
                        modifiers, KeyCharacterMap.VIRTUAL_KEYBOARD, 0, 0, InputDevice.SOURCE_KEYBOARD);
                if (!ui.injectInputEvent(event, false)) throw new IllegalStateException("Key rejected");
            }
        } finally {
            for (int i = pressed - 1; i >= 0; i--) {
                ui.injectInputEvent(new KeyEvent(down, SystemClock.uptimeMillis(), KeyEvent.ACTION_UP, codes[i], 0,
                        modifiers, KeyCharacterMap.VIRTUAL_KEYBOARD, 0, 0, InputDevice.SOURCE_KEYBOARD), false);
            }
        }
    }
    private static String screenshot(UiAutomation ui, Context context, JSONObject args) throws Exception {
        String format = args.optString("format", "png");
        if (!format.equals("png") && !format.equals("jpeg")) throw new IllegalArgumentException("Screenshot format must be png or jpeg");
        int quality = args.optInt("quality", 90);
        if (quality < 0 || quality > 100) throw new IllegalArgumentException("JPEG quality must be 0..100");
        Bitmap bitmap = ui.takeScreenshot();
        if (bitmap == null) throw new IllegalStateException("Screenshot unavailable");
        try {
            if (args.has("crop")) {
                JSONObject crop = args.getJSONObject("crop");
                Bitmap cropped = Bitmap.createBitmap(bitmap, crop.getInt("x"), crop.getInt("y"), crop.getInt("width"), crop.getInt("height"));
                if (cropped != bitmap) { bitmap.recycle(); bitmap = cropped; }
            }
            double scale = args.optDouble("scale", 1);
            if (!Double.isFinite(scale) || scale <= 0 || scale > 4) throw new IllegalArgumentException("Scale must be greater than 0 and at most 4");
            int maximum = args.optInt("max_size", 8192);
            if (maximum < 1 || maximum > 8192) throw new IllegalArgumentException("max_size must be 1..8192");
            scale = Math.min(scale, (double) maximum / Math.max(bitmap.getWidth(), bitmap.getHeight()));
            int width = Math.max(1, (int) Math.round(bitmap.getWidth() * scale));
            int height = Math.max(1, (int) Math.round(bitmap.getHeight() * scale));
            if (width != bitmap.getWidth() || height != bitmap.getHeight()) {
                Bitmap scaled = Bitmap.createScaledBitmap(bitmap, width, height, true); bitmap.recycle(); bitmap = scaled;
            }
            String name = "qa-" + UUID.randomUUID().toString().replace("-", "") + "." + format;
            File file = new File(context.getFilesDir(), name);
            try (FileOutputStream output = new FileOutputStream(file)) {
                if (!bitmap.compress(format.equals("png") ? Bitmap.CompressFormat.PNG : Bitmap.CompressFormat.JPEG, quality, output)) {
                    throw new IllegalStateException("Screenshot compression failed");
                }
            }
            return name;
        } finally { bitmap.recycle(); }
    }
}
