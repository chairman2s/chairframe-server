package com.github.chairman2s.eo1frame;

/** Plain Java, run by build.sh. */
public class NightTest {
    static void check(boolean ok, String what) {
        if (!ok) throw new AssertionError(what);
    }

    public static void main(String[] a) {
        Night over = new Night(Night.minutes("23:00"), Night.minutes("07:00"));
        check(!over.covers(22 * 60 + 59), "before");
        check(over.covers(23 * 60) && over.covers(0) && over.covers(6 * 60 + 59), "night");
        check(!over.covers(7 * 60) && !over.covers(12 * 60), "morning");
        check(over.untilChange(22 * 60) == 60 && over.untilChange(23 * 60) == 480, "until");
        check(over.untilChange(7 * 60) == 960 && over.untilChange(6 * 60 + 59) == 1, "until the morning");
        Night day = new Night(60, 360);
        check(day.covers(60) && day.covers(359) && !day.covers(360) && !day.covers(0), "the same day");
        for (int m = 0; m < 1440; m++) check(!Night.NEVER.covers(m), "never");
        for (String bad : new String[] {"24:00", "7:60", "x", "7", "07:00:00"}) {
            try {
                Night.minutes(bad);
            } catch (RuntimeException e) {
                continue;
            }
            throw new AssertionError(bad);
        }
        System.out.println("NightTest: ok");
    }
}
