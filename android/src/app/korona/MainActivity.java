package app.korona;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.webkit.CookieManager;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;

/** A thin shell around the web app: the same chat, settings and sign-in as in the browser. No logic lives here. */
public class MainActivity extends Activity {
    private WebView web;
    private LinearLayout offline;
    private String home;

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        Window w = getWindow();
        w.setStatusBarColor(Color.parseColor("#F6F3EE"));
        w.setNavigationBarColor(Color.parseColor("#F6F3EE"));
        w.getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR);
        home = getString(R.string.site_url);
        final String host = Uri.parse(home).getHost();

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.parseColor("#F6F3EE"));
        web = new WebView(this);
        web.setBackgroundColor(Color.parseColor("#F6F3EE"));
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        CookieManager.getInstance().setAcceptCookie(true);
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                Uri u = r.getUrl();
                if (host != null && host.equalsIgnoreCase(u.getHost()) && "https".equals(u.getScheme())) return false;
                try { startActivity(new Intent(Intent.ACTION_VIEW, u)); } catch (Exception ignored) { }
                return true;  // other sites open in the browser, never inside the app
            }
            @Override
            public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
                if (r.isForMainFrame()) { offline.setVisibility(View.VISIBLE); web.setVisibility(View.INVISIBLE); }
            }
            @Override
            public void onPageFinished(WebView v, String url) {
                CookieManager.getInstance().flush();  // keep the 30-day sign-in across app restarts
            }
        });
        root.addView(web, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        offline = new LinearLayout(this);
        offline.setOrientation(LinearLayout.VERTICAL);
        offline.setGravity(android.view.Gravity.CENTER);
        offline.setPadding(64, 64, 64, 64);
        offline.setVisibility(View.GONE);
        TextView t = new TextView(this);
        t.setText(R.string.offline);
        t.setTextSize(17);
        t.setTextColor(Color.parseColor("#2A1F1B"));
        t.setGravity(android.view.Gravity.CENTER);
        Button retry = new Button(this);
        retry.setText(R.string.retry);
        retry.setTextColor(Color.WHITE);
        retry.setBackgroundColor(Color.parseColor("#4A2E2A"));
        retry.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) { offline.setVisibility(View.GONE); web.setVisibility(View.VISIBLE); web.loadUrl(home); }
        });
        offline.addView(t);
        offline.addView(retry);
        root.addView(offline, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        setContentView(root);

        if (b != null) web.restoreState(b);
        else {
            Uri d = getIntent().getData();  // a /web/login#t=... link opened with the app keeps its token
            web.loadUrl(d != null && host != null && host.equalsIgnoreCase(d.getHost()) ? d.toString() : home);
        }
    }

    @Override
    protected void onSaveInstanceState(Bundle o) { super.onSaveInstanceState(o); web.saveState(o); }

    @Override
    public void onBackPressed() { if (web.canGoBack()) web.goBack(); else super.onBackPressed(); }
}
