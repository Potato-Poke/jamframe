package com.jamframe.tv;

import android.util.Log;

import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;

/** A tiny web server for the TV's own page (127.0.0.1:8765 only): the page, /state, and the covers. */
public class Local implements Runnable {
    static final int PORT = 8765;
    final Alone alone;
    ServerSocket socket;

    Local(Alone alone) {
        this.alone = alone;
    }

    void start() {
        try {
            socket = new ServerSocket(PORT, 8, InetAddress.getByName("127.0.0.1"));
            Thread t = new Thread(this, "jamframe-web");
            t.setDaemon(true);
            t.start();
        } catch (Exception e) {
            Log.w("jamframe", "no local server: " + e);
        }
    }

    @Override
    public void run() {
        while (!socket.isClosed()) {
            try {
                Socket client = socket.accept();
                Thread t = new Thread(() -> answer(client), "jamframe-request");
                t.setDaemon(true);
                t.start();
            } catch (Exception e) {
                return;
            }
        }
    }

    void answer(Socket client) {
        try (Socket c = client) {
            c.setSoTimeout(5000);
            String line = new BufferedReader(new InputStreamReader(c.getInputStream(), "UTF-8")).readLine();
            String path = line == null ? "" : line.split(" ")[1].split("\\?")[0];
            byte[] body = null;
            String kind = "application/json";
            if (path.equals("/")) {
                try (InputStream in = alone.context.getAssets().open("index.html")) {
                    body = Alone.read(in);
                }
                kind = "text/html; charset=utf-8";
            } else if (path.equals("/state")) {
                body = alone.state().toString().getBytes("UTF-8");
            } else if (path.startsWith("/cover/")) {
                body = alone.cover(path.substring(7));
                kind = "image/jpeg";
            }
            OutputStream out = c.getOutputStream();
            String head = body == null ? "HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                    : "HTTP/1.1 200 OK\r\nContent-Type: " + kind + "\r\nCache-Control: no-store\r\nContent-Length: " + body.length
                    + "\r\nConnection: close\r\n\r\n";
            out.write(head.getBytes("UTF-8"));
            if (body != null) out.write(body);
            out.flush();
        } catch (Exception e) {
            // the page went away mid-answer
        }
    }
}
