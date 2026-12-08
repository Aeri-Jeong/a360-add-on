package com.a360addon.pyrunner;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.TimeUnit;

/**
 * Python 하위 프로세스를 실행하는 핵심 코드. A360 SDK 타입을 쓰지 않아 단독 테스트가 된다.
 *
 * 약속(프로토콜):
 *  - 입력: JSON 한 덩어리를 표준 입력(stdin)으로 UTF-8로 보낸다. 명령줄에 넣지 않으므로 길이 제한이 없고
 *          비밀번호가 프로세스 목록에 보이지 않는다.
 *  - 출력: 환경 변수 A360PY_OUT 이 가리키는 파일에 Python 쪽이 JSON 객체를 UTF-8로 쓴다.
 *  - 표준 출력/오류는 끝부분만 남겨 진단에 쓴다.
 */
public final class PyCall {

    public static final int TAIL_CHARS = 4000;

    public static final class Result {
        public int exitCode = -1;
        public boolean timedOut;
        public String outJson;      // A360PY_OUT 파일 내용 (없으면 null)
        public String stdoutTail = "";
        public String stderrTail = "";
        public String startError;   // 프로세스를 아예 못 띄웠을 때
    }

    private PyCall() {}

    public static Result run(String python, List<String> args, String stdinJson,
                             long timeoutSec, Map<String, String> extraEnv) {
        Result r = new Result();
        Path out = null;
        Process p = null;
        try {
            out = Files.createTempFile("pyrunner-", ".json");
            Files.deleteIfExists(out); // 파이썬이 쓰지 않으면 '없음'으로 구분하기 위해
            List<String> cmd = new ArrayList<>();
            cmd.add(python);
            cmd.add("-X");
            cmd.add("utf8");
            cmd.addAll(args);
            ProcessBuilder pb = new ProcessBuilder(cmd);
            Map<String, String> env = pb.environment();
            env.put("A360PY_OUT", out.toString());
            env.put("PYTHONIOENCODING", "utf-8");
            env.put("PYTHONUTF8", "1");
            if (extraEnv != null) env.putAll(extraEnv);
            try {
                p = pb.start();
            } catch (IOException e) {
                r.startError = "Python을 실행하지 못했습니다 (" + python + "): " + e.getMessage();
                return r;
            }
            Tail so = new Tail(p.getInputStream());
            Tail se = new Tail(p.getErrorStream());
            so.start();
            se.start();
            try (OutputStream in = p.getOutputStream()) {
                in.write(stdinJson.getBytes(StandardCharsets.UTF_8));
            } catch (IOException ignored) {
                // 파이썬이 stdin을 읽지 않고 끝나면 파이프가 닫힐 수 있다. 결과로 판단한다.
            }
            boolean done = p.waitFor(Math.max(1, timeoutSec), TimeUnit.SECONDS);
            if (!done) {
                r.timedOut = true;
                p.descendants().forEach(ProcessHandle::destroyForcibly);
                p.destroyForcibly();
                p.waitFor(10, TimeUnit.SECONDS);
            } else {
                r.exitCode = p.exitValue();
            }
            so.join(5000);
            se.join(5000);
            r.stdoutTail = so.text();
            r.stderrTail = se.text();
            if (Files.isRegularFile(out)) {
                r.outJson = new String(Files.readAllBytes(out), StandardCharsets.UTF_8);
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            if (p != null) {
                p.descendants().forEach(ProcessHandle::destroyForcibly);
                p.destroyForcibly();
            }
            r.startError = "실행이 중단되었습니다";
        } catch (IOException e) {
            r.startError = "임시 파일 오류: " + e.getMessage();
        } finally {
            if (out != null) {
                try { Files.deleteIfExists(out); } catch (IOException ignored) { }
            }
        }
        return r;
    }

    /** 스트림을 끝까지 읽되 마지막 TAIL_CHARS 글자만 남긴다 (출력이 많아도 막히지 않게). */
    static final class Tail extends Thread {
        private final InputStream in;
        private final ByteArrayOutputStream buf = new ByteArrayOutputStream();

        Tail(InputStream in) {
            this.in = in;
            setDaemon(true);
        }

        @Override
        public void run() {
            byte[] b = new byte[8192];
            int n;
            try {
                while ((n = in.read(b)) > 0) {
                    synchronized (buf) {
                        buf.write(b, 0, n);
                        if (buf.size() > TAIL_CHARS * 8) {
                            byte[] all = buf.toByteArray();
                            buf.reset();
                            buf.write(all, all.length - TAIL_CHARS * 4, TAIL_CHARS * 4);
                        }
                    }
                }
            } catch (IOException ignored) { }
        }

        String text() {
            String s;
            synchronized (buf) {
                s = new String(buf.toByteArray(), StandardCharsets.UTF_8);
            }
            return s.length() > TAIL_CHARS ? s.substring(s.length() - TAIL_CHARS) : s;
        }
    }
}
