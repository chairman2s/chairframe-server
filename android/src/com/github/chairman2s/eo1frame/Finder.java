package com.github.chairman2s.eo1frame;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.HttpURLConnection;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.net.Socket;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

/**
 * Finds the server on the home network. First it asks everyone at once (discovery.py answers). A server in Docker does
 * not hear that, so then it knocks on every address nearby. Plain Java: tested on a computer (test/FinderTest.java).
 */
final class Finder {
    static final int PORT = 8090; // the server's, for both ways
    private static final byte[] QUESTION = "ChairFrame?".getBytes(StandardCharsets.US_ASCII);
    private static final String ANSWER = "ChairFrame ";
    private static final int LISTEN_MS = 1_500, KNOCK_MS = 700, READ_MS = 3_000, AT_ONCE = 48;

    private Finder() {}

    /** Addresses such as "http://192.168.1.13:8090"; takes up to ten seconds. */
    static List<String> find() {
        Set<InetAddress> everyone = new LinkedHashSet<>();
        Set<String> nearby = new LinkedHashSet<>();
        try {
            for (NetworkInterface n : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                if (!n.isUp() || n.isLoopback() || n.isPointToPoint()) continue;
                for (InterfaceAddress a : n.getInterfaceAddresses()) {
                    if (!(a.getAddress() instanceof Inet4Address) || !a.getAddress().isSiteLocalAddress()) continue;
                    if (a.getBroadcast() != null) everyone.add(a.getBroadcast());
                    nearby.addAll(around(a.getAddress().getAddress()));
                }
            }
        } catch (IOException e) {
            return Collections.emptyList(); // no network yet
        }
        List<String> found = ask(everyone, PORT);
        return found.isEmpty() ? knock(nearby, PORT) : found;
    }

    /** Every other address in the same /24: homes are rarely larger, and thousands would take minutes. */
    static List<String> around(byte[] own) {
        String net = (own[0] & 255) + "." + (own[1] & 255) + "." + (own[2] & 255) + ".";
        List<String> all = new ArrayList<>();
        for (int i = 1; i < 255; i++) if (i != (own[3] & 255)) all.add(net + i);
        return all;
    }

    /** The port in the server's answer, or -1 when it is something else. */
    static int port(String answer) {
        if (!answer.startsWith(ANSWER)) return -1;
        try {
            int p = Integer.parseInt(answer.substring(ANSWER.length()).trim());
            return p > 0 && p < 65_536 ? p : -1;
        } catch (NumberFormatException e) {
            return -1;
        }
    }

    static List<String> ask(Set<InetAddress> everyone, int port) {
        Set<String> found = new LinkedHashSet<>();
        try (DatagramSocket s = new DatagramSocket()) {
            s.setBroadcast(true);
            long end = System.nanoTime() + LISTEN_MS * 1_000_000L;
            for (int i = 0; i < 2; i++) { // twice: Wi-Fi loses some
                for (InetAddress a : everyone) {
                    try {
                        s.send(new DatagramPacket(QUESTION, QUESTION.length, a, port));
                    } catch (IOException e) { // this network does not let us; the next one may
                    }
                }
                long until = i == 0 ? end - LISTEN_MS * 500_000L : end;
                for (long left; (left = (until - System.nanoTime()) / 1_000_000L) > 0; ) {
                    s.setSoTimeout((int) left);
                    DatagramPacket p = new DatagramPacket(new byte[64], 64);
                    try {
                        s.receive(p);
                    } catch (IOException e) {
                        break;
                    }
                    int at = port(new String(p.getData(), 0, p.getLength(), StandardCharsets.US_ASCII));
                    String url = "http://" + p.getAddress().getHostAddress() + ":" + at;
                    if (at > 0 && !found.contains(url) && isServer(url)) found.add(url);
                }
            }
        } catch (IOException e) { // then the other way
        }
        return new ArrayList<>(found);
    }

    static List<String> knock(Set<String> hosts, int port) {
        List<String> found = Collections.synchronizedList(new ArrayList<>());
        ExecutorService pool = Executors.newFixedThreadPool(AT_ONCE);
        for (String host : hosts) {
            pool.execute(() -> {
                try (Socket s = new Socket()) {
                    s.connect(new InetSocketAddress(host, port), KNOCK_MS);
                } catch (IOException e) {
                    return; // nobody there
                }
                String url = "http://" + host + ":" + port;
                if (isServer(url)) found.add(url);
            });
        }
        pool.shutdown();
        try {
            pool.awaitTermination(30, TimeUnit.SECONDS);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
        pool.shutdownNow();
        List<String> sorted = new ArrayList<>(found);
        Collections.sort(sorted);
        return sorted;
    }

    /** Something else can answer at the same port. */
    static boolean isServer(String url) {
        try {
            return http("GET", url + "/api/ui/info", null).contains("\"ChairFrame-Server\"");
        } catch (IOException | RuntimeException e) {
            return false;
        }
    }

    /** A small request. The answer's text; anything but 200 is an IOException. */
    static String http(String method, String url, String json) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setConnectTimeout(READ_MS);
        c.setReadTimeout(READ_MS);
        c.setInstanceFollowRedirects(false);
        try {
            c.setRequestMethod(method);
            if (json != null) {
                byte[] body = json.getBytes(StandardCharsets.UTF_8);
                c.setDoOutput(true);
                c.setRequestProperty("Content-Type", "application/json");
                c.setFixedLengthStreamingMode(body.length);
                c.getOutputStream().write(body);
            }
            if (c.getResponseCode() != 200) throw new IOException("HTTP " + c.getResponseCode());
            try (InputStream in = c.getInputStream()) {
                ByteArrayOutputStream out = new ByteArrayOutputStream();
                byte[] buf = new byte[4096];
                for (int n; (n = in.read(buf)) > 0 && out.size() < 65_536; ) out.write(buf, 0, n);
                return new String(out.toByteArray(), StandardCharsets.UTF_8);
            }
        } finally {
            c.disconnect();
        }
    }
}
