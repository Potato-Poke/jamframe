package com.jamframe.tv;

import android.app.Activity;
import android.os.Build;
import android.os.Bundle;
import android.view.WindowManager;

/**
 * An invisible screen whose only job is to turn the TV on: the Hisense ignores a wake lock taken from the
 * background, but honours a screen that asks for it. The doorbell window then shows over whatever comes up.
 */
public class Wake extends Activity {
    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        if (Build.VERSION.SDK_INT >= 27) {
            setShowWhenLocked(true);
            setTurnScreenOn(true);
        } else {
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON | WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED);
        }
        getWindow().getDecorView().postDelayed(this::finish, 1500);
    }
}
