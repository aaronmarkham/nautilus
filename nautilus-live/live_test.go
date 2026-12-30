package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math/rand"
	"net/http"
	"os"
	"path/filepath"
	"reflect"
	"runtime"
	"sort"
	"strings"
	"testing"
	"time"
)

// The log and what it should add up to both come from the library: see testdata/make.py.
func stories(t *testing.T) (string, []Event) {
	dir := os.Getenv("NAUTILUS_TESTDATA")
	if dir == "" {
		dir = "testdata"
	}
	tail := &Tail{Path: filepath.Join(dir, "nautilus-log.jsonl")}
	events, bad, err := tail.read()
	if err != nil || bad != 0 || len(events) == 0 {
		t.Fatal(len(events), bad, err)
	}
	return dir, events
}

func TestThePictureIsWhatTheLibrarySays(t *testing.T) {
	dir, events := stories(t)
	raw, err := os.ReadFile(filepath.Join(dir, "expected.json"))
	if err != nil {
		t.Fatal(err)
	}
	want := map[string]struct {
		Facts    [][]any
		Chambers int
	}{}
	if err := json.Unmarshal(raw, &want); err != nil {
		t.Fatal(err)
	}
	w := newWorld()
	for _, e := range events {
		w.apply(e, 0)
	}
	line := func(f []any) string { b, _ := json.Marshal(f); return string(b) }
	for name, place := range want {
		p := w.Places[clean(name)]
		if p == nil {
			t.Errorf("%s is missing", name)
			continue
		}
		var got, exp []string
		for _, f := range p.Facts {
			got = append(got, line([]any{f.Key, f.Value, f.Given, f.Start, f.End, f.Disputed}))
		}
		for _, f := range place.Facts {
			f[1] = clean(f[1].(string))
			exp = append(exp, line(f))
		}
		sort.Strings(got)
		sort.Strings(exp)
		if !reflect.DeepEqual(got, exp) {
			t.Errorf("%s\n got %v\nwant %v", name, got, exp)
		}
		if n := len(p.chambers()); n != place.Chambers {
			t.Errorf("%s has %d chambers, not %d", name, n, place.Chambers)
		}
	}
}

func TestTheChainIsChecked(t *testing.T) {
	_, events := stories(t)
	check := func(events []Event) int {
		c := Chain{}
		for _, e := range events {
			c.add(e)
		}
		return c.Bad
	}
	if bad := check(events); bad != 0 {
		t.Fatal("a good log is called bad at", bad)
	}
	if bad := check(append(append([]Event{}, events[:5]...), events[6:]...)); bad != 6 {
		t.Error("a missing event wasn't noticed:", bad)
	}
	if bad := check(events[1:]); bad != 1 {
		t.Error("a missing start wasn't noticed:", bad)
	}
	was := events[3].Raw["entity"]
	events[3].Raw["entity"] = "K2"
	if bad := check(events); bad != 4 {
		t.Error("an edit wasn't noticed:", bad)
	}
	events[3].Raw["entity"] = was
}

func TestALogIsFollowedAsItGrows(t *testing.T) {
	_, events := stories(t)
	raw, _ := os.ReadFile("testdata/nautilus-log.jsonl")
	lines := bytes.SplitAfter(raw, []byte("\n"))
	path := filepath.Join(t.TempDir(), "nautilus-log.jsonl")
	tail := &Tail{Path: path}
	read := func(want int) {
		t.Helper()
		got, bad, err := tail.read()
		if err != nil || bad != 0 || len(got) != want {
			t.Fatal(len(got), bad, err, "wanted", want)
		}
	}
	write := func(b []byte) {
		f, _ := os.OpenFile(path, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o600)
		defer f.Close()
		f.Write(b)
	}
	read(0) // it needn't be there yet
	write(lines[0])
	read(1)
	write(lines[1][:20]) // half a line
	read(0)
	write(lines[1][20:])
	read(1)
	if err := os.WriteFile(path, lines[0][:10], 0o600); err != nil {
		t.Fatal(err)
	}
	if _, _, err := tail.read(); !errors.Is(err, errRewritten) {
		t.Fatal("a shorter log should be read again from the start:", err)
	}
	_ = events
}

func TestWhatAgentsWroteCannotDriveTheTerminal(t *testing.T) {
	nasty := "a\x1b[2Jb\x07\r\nc\u009b31md\u202ee"
	e := Event{Type: "shard_created", Entity: nasty, Said: []Said{{Key: nasty, Value: nasty, Who: nasty, Given: map[string]string{nasty: nasty}}},
		Changes: []Change{{What: "opened", Key: nasty, Value: nasty, At: nasty}, {What: "sealed", Key: nasty, Value: nasty, At: nasty, Why: nasty, ReplacedBy: nasty}},
		Raw:     map[string]any{}}
	v := newView("x")
	v.take(e, 1, true)
	for _, size := range [][2]int{{120, 40}, {60, 24}} {
		c := newCanvas(size[0], size[1], 0)
		v.draw(c, 1.5)
		if s := c.render("\n"); strings.ContainsAny(s, "\x1b\x07\r\u009b\u202e") || strings.Count(s, "\n") != size[1]-1 {
			t.Fatalf("%q", s)
		}
	}
}

func TestEveryFrameFillsItsWindow(t *testing.T) {
	_, events := stories(t)
	for _, size := range [][2]int{{1, 1}, {29, 9}, {30, 10}, {50, 14}, {71, 20}, {72, 20}, {100, 30}, {220, 70}} {
		v := newView("x")
		v.Queue = append([]Event{}, events...)
		for now := 0.0; now < 20; now += .7 {
			v.step(now)
			c := newCanvas(size[0], size[1], 0)
			v.draw(c, now)
			rows := strings.Split(c.render("\n"), "\n")
			if len(rows) != size[1] {
				t.Fatal(size, len(rows))
			}
			for _, r := range rows {
				if textWidth(r) != size[0] {
					t.Fatalf("%v: %d wide: %q", size, textWidth(r), r)
				}
			}
		}
	}
}

func TestAQueuePlaysInOrderAndHurriesWhenLong(t *testing.T) {
	_, events := stories(t)
	v := newView("x")
	v.Queue = append([]Event{}, events[:3]...)
	v.step(1)
	if v.Chain.N != 1 {
		t.Fatal(v.Chain.N)
	}
	v.Paused = true
	v.step(9)
	if v.Chain.N != 1 {
		t.Fatal("it went on while paused")
	}
	v.Paused = false
	v.Queue = append([]Event{}, events[1:]...)
	for now := 10.0; now < 50; now += .05 {
		v.step(now)
	}
	if v.Chain.N != len(events) || v.Chain.Bad != 0 {
		t.Fatal("still waiting after 40 seconds:", v.Chain.N, "of", len(events), v.Chain.Bad)
	}
}

func TestAFrameIsQuick(t *testing.T) {
	_, events := stories(t)
	v := newView("x")
	for _, e := range events {
		v.take(e, 0, false)
	}
	begun := time.Now()
	for i := 0; i < 10; i++ {
		c := newCanvas(200, 60, 24)
		v.draw(c, float64(i))
		c.render("\r\n")
	}
	if each := time.Since(begun) / 10; each > 300*time.Millisecond {
		t.Error("a frame takes", each)
	} else {
		t.Log("a 200x60 frame takes", each)
	}
}

func TestTheDemoPlaysAtItsOwnPaceAndAgain(t *testing.T) {
	tail := &Tail{Told: demoLog}
	for i := 0; i < 2; i++ {
		events, bad, err := tail.read()
		if len(events) < 20 || bad != 0 || err != nil {
			t.Fatal(len(events), bad, err)
		}
		if more, _, _ := tail.read(); len(more) != 0 {
			t.Fatal("it was told twice")
		}
		v := newView("")
		v.Pace, v.Steady, v.Queue = 1, true, events
		for now := 1.0; now < 10.5; now += .05 {
			v.step(now)
		}
		told := 0 // a quote goes with the claim it is for
		for _, e := range events[:v.Chain.N] {
			if e.Type != "facts_quoted" {
				told++
			}
		}
		if told < 9 || told > 11 {
			t.Error("in ten seconds it told", told)
		}
		for now := 11.0; now < 60; now += .05 {
			v.step(now)
		}
		if v.Chain.N != len(events) || v.Chain.Bad != 0 {
			t.Error(v.Chain.N, v.Chain.Bad)
		}
		tail.off, tail.rest = 0, nil
	}
}

const asked = `
{"type":"ask_started","entity":"how?","question":"how?"}
{"type":"ask_named","entity":"how?","name":"Weekday job"}
{"type":"ask_planned","entity":"Weekday job","question":"how?","searches":["a"],"keys":["time zone","targets"]}
{"type":"ask_searched","entity":"Weekday job","phrase":"a","found":[{"title":"Rules","url":"https://d/r"}]}
{"type":"ask_chose","entity":"Weekday job","pages":[{"title":"Rules","url":"https://d/r"},{"title":"Gone","url":"https://d/g"}]}
{"type":"page_failed","entity":"Weekday job","title":"Gone","url":"https://d/g","why":"not_found"}
{"type":"page_read","entity":"Weekday job","title":"Rules","url":"https://d/r","chars":90}
{"type":"facts_quoted","entity":"Weekday job","title":"Rules","url":"https://d/r","quotes":[{"claim":"c1","quote":"Rules use UTC"}],"refused":[{"key":"targets","value":"7","quote":"seven"}]}
{"type":"shard_created","entity":"Weekday job","said":[{"claim":"c1","key":"time zone","value":"UTC","at":"2026","who":"Rules"}],"changes":[{"what":"opened","key":"time zone","value":"UTC","at":"2026"}]}
{"type":"ask_answered","entity":"Weekday job","question":"how?","lines":[{"part":"answer","text":"It runs in UTC.","cites":[1]},{"part":"steps","text":"cron(0 9)","cites":[1],"worked_out":true}],"missing":["who pays"],"facts":[{"key":"time zone","value":"UTC"}]}
{"type":"ask_finished","entity":"Weekday job","seconds":3}`

func screen(v *View, w, h int) string {
	c := newCanvas(w, h, 0)
	v.draw(c, 99)
	return c.render("\n")
}

func TestAQuestionIsFollowedToItsAnswerAndBackToItsSource(t *testing.T) {
	events, bad := (&Tail{}).take([]byte(asked + "\n"))
	if bad != 0 {
		t.Fatal(bad)
	}
	v := newView("x")
	for i, e := range events {
		v.take(e, float64(i), true)
		if i == 6 && (v.place().Stage != "reading" || !strings.Contains(screen(v, 120, 36), "reading, 1 of 2 done")) {
			t.Error("it doesn't say what is going on:", v.place().Stage)
		}
	}
	if len(v.World.Order) != 1 || v.Focus != "Weekday job" {
		t.Fatal(v.World.Order, v.Focus)
	}
	see := func(what ...string) {
		t.Helper()
		s := screen(v, 120, 36)
		for _, w := range what {
			if !strings.Contains(s, w) {
				t.Errorf("%q isn't in\n%s", w, s)
			}
		}
	}
	press := func(keys ...string) {
		for _, k := range keys {
			v.press(k, &Worker{}, &Tail{Path: "x"})
		}
	}
	see("It runs in UTC. [1]", "cron(0 9) [1] (worked out, not quoted)", "Not settled: who pays")
	press("down", "enter")
	see("“Rules use UTC”", "https://d/r", "True now")
	press("esc")
	see("Based on")
	press("right", "right")
	see("1 facts, 1 refused", "failed: not_found")
	press("enter")
	see("Refused: targets 7", "“Rules use UTC”")
	press("down", "down", "enter")
	see("True now")
	press("esc")
	see("Refused: targets 7")
	press("esc")
	see("failed: not_found")
	if v.Page != nil || v.Detail != nil {
		t.Error("something is still open")
	}
}

func TestAnyKeysInAnyOrderAreSafe(t *testing.T) {
	_, events := stories(t)
	more, _ := (&Tail{}).take([]byte(asked + "\n"))
	events = append(events, more...)
	keys := []string{"up", "down", "down", "enter", "esc", "tab", "backtab", "left", "right", "f", " ", "+", "-"}
	rng := rand.New(rand.NewSource(3))
	v := newView("x")
	v.Queue = events
	for i := 0; i < 3000; i++ {
		v.step(float64(i) * .1)
		v.press(keys[rng.Intn(len(keys))], &Worker{}, &Tail{Path: "x"})
		if i%10 == 0 {
			size := [][2]int{{120, 36}, {60, 24}, {30, 10}}[i/10%3]
			for _, r := range strings.Split(screen(v, size[0], size[1]), "\n") {
				if textWidth(r) != size[0] {
					t.Fatalf("%d wide: %q", textWidth(r), r)
				}
			}
		}
	}
}

func TestKeysAreReadWhateverPiecesTheyComeIn(t *testing.T) {
	all := []byte("aé山\x1b[A\x1b[1;5C\x1bOB\x1b[Z\t\r\x7f")
	want := []string{"a", "é", "山", "up", "right", "down", "backtab", "tab", "enter", "back"}
	got, held := decode(all)
	if !reflect.DeepEqual(got, want) || held != nil {
		t.Fatal(got, held)
	}
	got, held = decode(all[:2])
	more, _ := decode(append(held, all[2:]...))
	if !reflect.DeepEqual(append(got, more...), want) {
		t.Fatal(got, more)
	}
	if got, _ := decode([]byte{0x1b}); !reflect.DeepEqual(got, []string{"esc"}) {
		t.Fatal(got)
	}
}

func TestAQuestionIsTypedAndHandedOver(t *testing.T) {
	dir := t.TempDir()
	exe, _ := os.Executable()
	t.Setenv("NAUTILUS_CMD", exe)
	t.Setenv("STAND_IN", dir)
	v, work := newView("x"), &Worker{Store: "a store", Pages: 4}
	for _, k := range []string{"/", "q", "x", "back", " ", "$", "(", ")", "enter"} {
		if v.press(k, work, nil) {
			t.Fatal("it stopped at", k)
		}
	}
	if !v.Running || v.Typing {
		t.Fatal(v.Note)
	}
	if work.ask("another") == nil {
		t.Error("two at once")
	}
	for i := 0; i < 200; i++ {
		if said, done := work.poll(); done {
			if said != "no such luck" {
				t.Errorf("%q", said)
			}
			got, _ := os.ReadFile(filepath.Join(dir, "args"))
			if !strings.HasSuffix(string(got), "--store|a store|ask|--pages|4|--|q $()") {
				t.Errorf("%s", got)
			}
			return
		}
		time.Sleep(50 * time.Millisecond)
	}
	t.Fatal("it never ended")
}

// With STAND_IN set, this program plays the part of the nautilus command in the test above.
func TestMain(m *testing.M) {
	if dir := os.Getenv("FAKE_CLAUDE"); dir != "" {
		in := filepath.Join(dir, "in")
		if os.Args[2] == "login" {
			os.WriteFile(in, nil, 0o600)
		} else if _, err := os.Stat(in); err != nil {
			os.Stdout.WriteString(`{"loggedIn": false}`)
			os.Exit(1)
		} else {
			os.Stdout.WriteString(`{"loggedIn": true}`)
		}
		os.Exit(0)
	}
	if dir := os.Getenv("STAND_IN"); dir != "" {
		os.WriteFile(filepath.Join(dir, "args"), []byte(strings.Join(os.Args, "|")), 0o600)
		os.Stderr.WriteString("Working\nError: no such luck\n")
		os.Exit(1)
	}
	os.Exit(m.Run())
}

func TestAFeedTakesItsRulesAlong(t *testing.T) {
	dir := t.TempDir()
	exe, _ := os.Executable()
	t.Setenv("NAUTILUS_CMD", exe)
	t.Setenv("STAND_IN", dir)
	work := &Worker{Store: "s"}
	if err := work.feed("a b.jsonl", "my rules.yaml", .5, true); err != nil {
		t.Fatal(err)
	}
	for i := 0; i < 200; i++ {
		if _, done := work.poll(); done {
			got, _ := os.ReadFile(filepath.Join(dir, "args"))
			if !strings.HasSuffix(string(got), "--store|s|observe|--live|--wait|0.5|--one|--rules|my rules.yaml|--|a b.jsonl") {
				t.Errorf("%s", got)
			}
			return
		}
		time.Sleep(50 * time.Millisecond)
	}
	t.Fatal("it never ended")
}

func TestOnlyARulesFileIsNewsAboutTheRules(t *testing.T) {
	events, _ := (&Tail{}).take([]byte(`{"type":"rules_changed","file":"nautilus.yaml"}` + "\n" + `{"type":"rules_changed"}` + "\n"))
	if a, b := tell(events[0]), tell(events[1]); len(a) != 1 || !strings.Contains(a[0].Text, "nautilus.yaml") || len(b) != 0 {
		t.Fatal(a, b)
	}
}

func TestOnlyWebPagesAreOpened(t *testing.T) {
	for _, url := range []string{"", "file:///etc/passwd", "http://x", "javascript:x", "https://x/\" & calc", "https://x|y"} {
		if browse(url) {
			t.Error("opened", url)
		}
	}
}

func TestItOffersToSignInBeforeItStarts(t *testing.T) {
	dir := t.TempDir()
	exe, _ := os.Executable()
	raw, err := os.ReadFile(exe)
	if err != nil {
		t.Fatal(err)
	}
	name := "claude"
	if runtime.GOOS == "windows" {
		name += ".exe"
	}
	if err := os.WriteFile(filepath.Join(dir, name), raw, 0o700); err != nil {
		t.Fatal(err)
	}
	t.Setenv("PATH", dir)
	t.Setenv("FAKE_CLAUDE", dir)
	t.Setenv("NAUTILUS_MODEL_CMD", "")
	in := filepath.Join(dir, "in")
	offered := func(answer string) bool {
		var out bytes.Buffer
		signIn(strings.NewReader(answer), &out)
		return strings.Contains(out.String(), "Sign in now?")
	}
	if !offered("n\n") {
		t.Fatal("it didn't ask")
	}
	if _, err := os.Stat(in); err == nil {
		t.Fatal("it signed in after a no")
	}
	if !offered("\n") {
		t.Fatal("it didn't ask again")
	}
	if _, err := os.Stat(in); err != nil {
		t.Fatal("it didn't sign in")
	}
	if offered("") {
		t.Fatal("it asked someone who is signed in")
	}
}

func TestAQuestionThatFailedIsNotLeftInTheWay(t *testing.T) {
	failed := `{"type":"ask_started","entity":"how?","question":"how?"}
{"type":"ask_failed","entity":"how?","why":"nobody is signed in"}`
	events, _ := (&Tail{}).take([]byte(failed + asked + "\n"))
	v := newView("x")
	for i, e := range events {
		v.take(e, float64(i), true)
		if i == 1 && !strings.Contains(screen(v, 120, 36), "× nobody is signed in") {
			t.Error("it doesn't say why it stopped")
		}
	}
	events, _ = (&Tail{}).take([]byte(strings.ReplaceAll(failed, "how?", "another?") + "\n"))
	for _, e := range events {
		v.take(e, 50, true)
	}
	if v.Focus != "another?" {
		t.Fatal(v.Focus)
	}
	for i := 0; i < 3; i++ {
		v.press("tab", &Worker{}, nil)
		if v.Focus != "Weekday job" {
			t.Fatal("went to", v.Focus)
		}
	}
	if s := screen(v, 120, 36); strings.Contains(strings.SplitN(s, "\n", 2)[0], "another?") {
		t.Error("it is still in the header")
	}
}

func TestTheSameSubjectInAnotherCaseIsOnePlace(t *testing.T) {
	events, _ := (&Tail{}).take([]byte(asked + "\n" + strings.ReplaceAll(asked[1:], `"Weekday job"`, `"weekday  JOB"`) + "\n"))
	v := newView("x")
	for i, e := range events {
		v.take(e, float64(i), true)
	}
	if len(v.World.Order) != 1 || strings.Contains(screen(v, 120, 36), "no longer on record") {
		t.Fatal(v.World.Order)
	}
}

func TestAnEventThatDoesNotFitStillCounts(t *testing.T) {
	events, bad := (&Tail{}).take([]byte(`{"type":"claims_fetched","new":1,"missing":2,"refused":3,"entity":"","hash":"x","prev_event_hash":null}` + "\n"))
	if bad != 0 || len(events) != 1 || events[0].New != 1 {
		t.Fatal(events, bad)
	}
	if lines := tell(events[0]); len(lines) != 1 || !strings.Contains(lines[0].Text, "another store") {
		t.Fatal(lines)
	}
	if _, bad := (&Tail{}).take([]byte("{nonsense\n")); bad != 1 {
		t.Fatal("nonsense was taken for an event")
	}
}

func TestAQuestionNobodyIsWorkingOnIsNotShownAsRunning(t *testing.T) {
	cut := strings.Join(strings.Split(asked, "\n")[:8], "\n") + "\n" // up to page_read
	events, _ := (&Tail{}).take([]byte(cut))
	v := newView("x")
	v.Queue, v.over = events, true
	for now := 1.0; now < 9; now += .1 {
		v.step(now)
	}
	if s := screen(v, 120, 36); strings.Contains(s, "1 of 2 done") || v.place().Failed == "" {
		t.Fatal(s)
	}
	if !quiet(Event{TS: "2020-01-01T00:00:00Z"}) || quiet(Event{TS: time.Now().UTC().Format(time.RFC3339Nano)}) {
		t.Fatal("it can't tell an old log from one in use")
	}
	more, _ := (&Tail{}).take([]byte(asked + "\n")) // it is asked again, and works
	for _, e := range more {
		v.take(e, 20, true)
	}
	if v.place().Failed != "" || !strings.Contains(screen(v, 120, 36), "It runs in UTC.") {
		t.Fatal("it still says that it was stopped")
	}
}

func TestAFactFromAnEarlierReadingSaysSo(t *testing.T) {
	events, _ := (&Tail{}).take([]byte(strings.Replace(asked, `"facts":[{"key"`, `"facts":[{"unconfirmed":true,"key"`, 1) + "\n"))
	v := newView("x")
	for _, e := range events {
		v.take(e, 1, true)
	}
	if !strings.Contains(screen(v, 120, 36), "from an earlier reading") {
		t.Fatal(screen(v, 120, 36))
	}
}

func library(t *testing.T) (*Library, string, func(method, url string, change func(*http.Request)) (int, string, http.Header)) {
	dir := t.TempDir()
	page := []byte("# Rules\n\nRules use UTC. <script>alert(1)</script>\n")
	sum := sha256.Sum256(page)
	sha := hex.EncodeToString(sum[:])
	os.Mkdir(filepath.Join(dir, "pages"), 0o700)
	os.WriteFile(filepath.Join(dir, "pages", sha+".md"), page, 0o600)
	os.WriteFile(filepath.Join(dir, "secret.md"), []byte("secret"), 0o600)
	log := strings.ReplaceAll(asked[1:], `"chars":90`, `"chars":90,"ts":"2026-10-01T00:00:00Z","sha256":"`+sha+`"`) + "\n"
	os.WriteFile(filepath.Join(dir, "nautilus-log.jsonl"), []byte(log), 0o600)
	l := &Library{Path: filepath.Join(dir, "nautilus-log.jsonl")}
	base, err := l.serve()
	if err != nil {
		t.Fatal(err)
	}
	return l, sha, func(method, url string, change func(*http.Request)) (int, string, http.Header) {
		t.Helper()
		r, _ := http.NewRequest(method, strings.TrimSuffix(base, "/")+url, nil)
		if change != nil {
			change(r)
		}
		got, err := http.DefaultClient.Do(r)
		if err != nil {
			t.Fatal(err)
		}
		defer got.Body.Close()
		b, _ := io.ReadAll(got.Body)
		return got.StatusCode, string(b), got.Header
	}
}

func TestTheLibraryLeadsFromAShellToItsBooks(t *testing.T) {
	l, sha, ask := library(t)
	_, raw, _ := ask("GET", "/data", nil)
	var got struct {
		Seen   string
		Shells []struct {
			Name string
			Keys []struct {
				Name  string
				Facts []struct {
					Value, State string
					Voices       []struct{ Book, SHA, Quote string }
				}
			}
		}
		Books []struct {
			ID       string
			Editions []struct{ SHA, Read string }
		}
	}
	if err := json.Unmarshal([]byte(raw), &got); err != nil {
		t.Fatal(err, raw)
	}
	f := got.Shells[0].Keys[0].Facts[0]
	if f.Value != "UTC" || f.State != "now" || f.Voices[0].SHA != sha || f.Voices[0].Quote != "Rules use UTC" || got.Books[0].ID != f.Voices[0].Book {
		t.Fatal(raw)
	}
	if code, _, _ := ask("GET", "/data?seen="+got.Seen, nil); code != http.StatusNoContent {
		t.Error("the same was sent again:", code)
	}
	// The page is looked at again, and has changed. Nothing has read the new one yet.
	log, _ := os.OpenFile(l.Path, os.O_APPEND|os.O_WRONLY, 0)
	fmt.Fprintf(log, `{"type":"page_checked","entity":"Weekday job","title":"Rules","url":"https://d/r","sha256":"%064d","ts":"2026-12-29T00:00:00Z","changed":true}`+"\n", 7)
	log.Close()
	_, raw, _ = ask("GET", "/data?seen="+got.Seen, nil)
	if err := json.Unmarshal([]byte(raw), &got); err != nil || len(got.Books[0].Editions) != 2 || got.Shells[0].Keys[0].Facts[0].Voices[0].SHA != sha {
		t.Fatal(err, raw)
	}
}

func TestABookCanBeALineAndALink(t *testing.T) {
	l := &Library{Told: demoLog}
	base, err := l.serve()
	if err != nil {
		t.Fatal(err)
	}
	got, err := http.Get(base + "data")
	if err != nil {
		t.Fatal(err)
	}
	defer got.Body.Close()
	var all struct {
		Books  []struct{ ID, URL string }
		Shells []struct {
			Keys []struct {
				Facts []struct {
					Voices []struct{ Quote, Note string }
				}
			}
		}
	}
	if err := json.NewDecoder(got.Body).Decode(&all); err != nil {
		t.Fatal(err)
	}
	for _, b := range all.Books {
		if b.URL == "" {
			t.Error("nothing to read for", b.ID)
		}
	}
	notes := 0
	for _, s := range all.Shells {
		for _, k := range s.Keys {
			for _, f := range k.Facts {
				for _, v := range f.Voices {
					if v.Quote == "" {
						t.Error("no line for", f)
					}
					if v.Note != "" {
						notes++
					}
				}
			}
		}
	}
	if len(all.Books) < 14 || notes == 0 {
		t.Error(len(all.Books), notes)
	}
}

func TestTheLibraryIsOnlyForThisComputer(t *testing.T) {
	l, sha, ask := library(t)
	if code, text, h := ask("GET", "/page?sha="+sha, nil); code != 200 || !strings.Contains(text, "Rules use UTC") || !strings.HasPrefix(h.Get("Content-Type"), "text/plain") || h.Get("X-Altered") != "" {
		t.Error(code, text, h)
	}
	os.WriteFile(filepath.Join(filepath.Dir(l.Path), "pages", sha+".md"), []byte("changed"), 0o600)
	if _, _, h := ask("GET", "/page?sha="+sha, nil); h.Get("X-Altered") != "yes" {
		t.Error("an altered copy wasn't noticed")
	}
	for _, url := range []string{"/page?sha=../secret", "/page?sha=..%2Fsecret", "/page", "/secret.md", "/pages/" + sha + ".md", "/page?sha=" + strings.ToUpper(sha) + "x"} {
		if code, text, _ := ask("GET", url, nil); code != http.StatusNotFound {
			t.Error(url, code, text)
		}
	}
	// Another name for this address is how a web page elsewhere would get in.
	if code, _, _ := ask("GET", "/data", func(r *http.Request) { r.Host = "evil.example:8717" }); code != http.StatusForbidden {
		t.Error("another name got in:", code)
	}
	key := func(k string) func(*http.Request) { return func(r *http.Request) { r.Header.Set("X-Nautilus-Key", k) } }
	for _, k := range []string{"", "KEY-GOES-HERE", l.key + "0"} {
		if code, _, _ := ask("POST", "/refresh?shell=Weekday+job", key(k)); code != http.StatusForbidden {
			t.Error("it took the key", k, code)
		}
	}
	if code, _, _ := ask("POST", "/refresh?shell=--check", key(l.key)); code != http.StatusNotFound {
		t.Error("a shell that isn't there:", code)
	}
	if code, _, _ := ask("DELETE", "/data", nil); code != http.StatusMethodNotAllowed {
		t.Error(code)
	}
	_, page, h := ask("GET", "/", nil)
	if !strings.Contains(page, l.key) || !strings.Contains(h.Get("Content-Security-Policy"), "default-src 'none'") {
		t.Error("the page is missing its key or its policy")
	}
	if strings.Contains(page, "innerHTML") || strings.Contains(page, "https://cdn") {
		t.Error("text could become markup, or something is loaded from elsewhere")
	}
}

func TestARefreshIsHandedOver(t *testing.T) {
	l, _, ask := library(t)
	dir := t.TempDir()
	exe, _ := os.Executable()
	t.Setenv("NAUTILUS_CMD", exe)
	t.Setenv("STAND_IN", dir)
	if code, text, _ := ask("POST", "/refresh?shell=Weekday+job&only=check", func(r *http.Request) { r.Header.Set("X-Nautilus-Key", l.key) }); code != http.StatusAccepted {
		t.Fatal(code, text)
	}
	for i := 0; i < 200; i++ {
		if _, raw, _ := ask("GET", "/data", nil); strings.Contains(raw, "no such luck") {
			got, _ := os.ReadFile(filepath.Join(dir, "args"))
			if !strings.HasSuffix(string(got), "|refresh|--check|--|Weekday job") {
				t.Errorf("%s", got)
			}
			return
		}
		time.Sleep(50 * time.Millisecond)
	}
	t.Fatal("it never said how that went")
}
