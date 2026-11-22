package dev.apppilot.helper;

import android.app.Activity;
import android.os.Bundle;
import android.view.GestureDetector;
import android.view.MotionEvent;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.SeekBar;
import android.widget.TextView;

/** Disposable standalone fixture, packaged under a different application ID. */
public final class FixtureActivity extends Activity {
    private int taps;
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        LinearLayout layout = new LinearLayout(this); layout.setOrientation(LinearLayout.VERTICAL); layout.setPadding(24, 24, 24, 24);
        TextView title = new TextView(this); title.setText("AppPilot disposable fixture"); layout.addView(title);
        EditText input = new EditText(this); input.setSingleLine(false); input.setHint("QA input"); input.setContentDescription("QA text input"); layout.addView(input);
        Button button = new Button(this); button.setText("Tap count: 0"); button.setContentDescription("QA tap target");
        button.setOnClickListener(view -> button.setText("Tap count: " + (++taps)));
        button.setOnLongClickListener(view -> { button.setText("Long press observed"); return true; }); layout.addView(button);
        SeekBar seek = new SeekBar(this); seek.setContentDescription("QA drag target"); seek.setMax(100); layout.addView(seek);
        TextView gesture = new TextView(this); gesture.setText("QA gesture surface"); gesture.setContentDescription("QA gesture surface"); gesture.setMinHeight(300);
        GestureDetector detector = new GestureDetector(this, new GestureDetector.SimpleOnGestureListener() {
            @Override public boolean onDown(MotionEvent event) { return true; }
            @Override public boolean onDoubleTap(MotionEvent event) { gesture.setText("Double tap observed"); return true; }
        });
        gesture.setOnTouchListener((view,event) -> { if (event.getPointerCount()>1) gesture.setText("Multitouch observed"); detector.onTouchEvent(event); return true; }); layout.addView(gesture);
        ScrollView scroll = new ScrollView(this); LinearLayout items = new LinearLayout(this); items.setOrientation(LinearLayout.VERTICAL);
        for(int i=0;i<30;i++){TextView row=new TextView(this);row.setText("Fixture scroll row "+i);row.setPadding(8,20,8,20);items.addView(row);}scroll.addView(items);layout.addView(scroll,new LinearLayout.LayoutParams(-1,0,1));
        setContentView(layout);
    }
}
