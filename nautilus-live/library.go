package main

import (
	"bytes"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	_ "embed"
	"encoding/hex"
	"encoding/json"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"sync"
)

//go:embed library.html
var libraryPage []byte

// Library shows a store in a browser. It only reads, and only this computer can reach it.
type Library struct {
	Path string // the log
	Told []byte // the whole log, if it isn't in a file

	mu    sync.Mutex
	world *World
	chain Chain
	tail  *Tail
	host  string
	key   string // only the page we served knows it
	work  Worker
	doing string // what the worker is at, and for which shell
	about string
	said  string // how that went, if it went wrong
	turns int    // counts what the log doesn't
	lost  int    // lines that can't be read
}

func (l *Library) serve() (string, error) {
	at, err := net.Listen("tcp", "127.0.0.1:8717") // the same each time if it can be, so that it can be bookmarked
	if err != nil {
		if at, err = net.Listen("tcp", "127.0.0.1:0"); err != nil {
			return "", err
		}
	}
	l.host = at.Addr().String()
	secret := make([]byte, 16)
	if _, err := rand.Read(secret); err != nil {
		return "", err
	}
	l.key, l.work.Store = hex.EncodeToString(secret), filepath.Dir(l.Path)
	go http.Serve(at, l)
	return "http://" + l.host + "/", nil
}

var hexSHA = regexp.MustCompile(`^[0-9a-f]{64}$`)

func (l *Library) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	h := w.Header()
	h.Set("Cache-Control", "no-store")
	h.Set("X-Content-Type-Options", "nosniff")
	h.Set("Referrer-Policy", "no-referrer")
	h.Set("Cross-Origin-Resource-Policy", "same-origin")
	// Pages are other people's text. Nothing on this one is loaded from elsewhere, or sent anywhere.
	h.Set("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
	// A web page elsewhere could give its own name this address, and read along. The name would show.
	if r.Host != l.host {
		http.Error(w, "this is only for this computer", http.StatusForbidden)
		return
	}
	if r.Method == http.MethodPost && r.URL.Path == "/refresh" {
		l.refresh(w, r)
		return
	}
	if r.Method != http.MethodGet {
		http.Error(w, "this only shows things", http.StatusMethodNotAllowed)
		return
	}
	switch {
	case r.URL.Path == "/":
		h.Set("Content-Type", "text/html; charset=utf-8")
		w.Write(bytes.Replace(libraryPage, []byte("KEY-GOES-HERE"), []byte(l.key), 1))
	case r.URL.Path == "/data":
		l.mu.Lock()
		defer l.mu.Unlock()
		if err := l.catchUp(); err != nil {
			http.Error(w, err.Error(), http.StatusInternalServerError)
			return
		}
		if said, done := l.work.poll(); done {
			l.doing, l.said = "", said
			l.turns++
		}
		if r.URL.Query().Get("seen") == l.seen() {
			w.WriteHeader(http.StatusNoContent)
			return
		}
		h.Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(l.catalogue())
	case r.URL.Path == "/page":
		sha := r.URL.Query().Get("sha")
		if !hexSHA.MatchString(sha) {
			http.Error(w, "no such edition", http.StatusNotFound)
			return
		}
		text, err := os.ReadFile(filepath.Join(filepath.Dir(l.Path), "pages", sha+".md"))
		if err != nil {
			http.Error(w, "no copy was kept", http.StatusNotFound)
			return
		}
		sum := sha256.Sum256(text)
		if hex.EncodeToString(sum[:]) != sha {
			h.Set("X-Altered", "yes")
		}
		h.Set("Content-Type", "text/plain; charset=utf-8")
		w.Write(text)
	default:
		http.NotFound(w, r)
	}
}

func (l *Library) seen() string {
	return strconv.Itoa(l.chain.N) + "." + strconv.Itoa(l.turns) + "." + strconv.Itoa(l.lost)
}

// refresh has the pages behind one shell fetched again. It is the only thing the page can ask for.
func (l *Library) refresh(w http.ResponseWriter, r *http.Request) {
	if l.Told != nil || subtle.ConstantTimeCompare([]byte(r.Header.Get("X-Nautilus-Key")), []byte(l.key)) != 1 {
		http.Error(w, "not from here", http.StatusForbidden)
		return
	}
	l.mu.Lock()
	defer l.mu.Unlock()
	if err := l.catchUp(); err != nil {
		http.Error(w, err.Error(), http.StatusInternalServerError)
		return
	}
	name, check := r.URL.Query().Get("shell"), r.URL.Query().Get("only") == "check"
	if l.world.Places[name] == nil {
		http.Error(w, "there is no such shell", http.StatusNotFound)
		return
	}
	if err := l.work.refresh(name, check); err != nil {
		http.Error(w, clean(err.Error()), http.StatusConflict)
		return
	}
	l.doing, l.about, l.said = map[bool]string{true: "checking", false: "reading"}[check], name, ""
	l.turns++
	w.WriteHeader(http.StatusAccepted)
}

func (l *Library) catchUp() error {
	if l.tail == nil {
		l.tail, l.world, l.chain = &Tail{Path: l.Path, Told: l.Told}, newWorld(), Chain{}
		l.lost = 0
	}
	events, bad, err := l.tail.read()
	if err == errRewritten {
		l.tail = nil
		return l.catchUp()
	}
	l.lost += bad
	for _, e := range events {
		l.chain.add(e)
		l.world.apply(e, 0)
	}
	return err
}

type M = map[string]any

// catalogue is everything the page shows, apart from the text of the pages.
func (l *Library) catalogue() M {
	shells, books := []M{}, map[string]M{}
	order := []string{}
	book := func(url, title string) string {
		id := url
		if id == "" {
			id = "by:" + title
		}
		if books[id] == nil {
			editions := []M{}
			for _, e := range l.world.Editions[url] {
				editions = append(editions, M{"sha": e.SHA, "read": e.Read, "chars": e.Chars})
			}
			if len(editions) == 0 { // somebody who said something, and no page
				editions = append(editions, M{"sha": "", "read": "", "chars": 0})
			}
			seen := []M{}
			for _, s := range l.world.Seen[url] {
				seen = append(seen, M{"sha": s.SHA, "read": s.Read})
			}
			books[id] = M{"id": id, "url": url, "title": title, "editions": editions, "seen": seen, "gone": l.world.Gone[url]}
			order = append(order, id)
		}
		return id
	}
	for _, name := range l.world.Order {
		p := l.world.Places[name]
		if len(p.Claims) == 0 {
			continue
		}
		doubted := map[string]bool{}
		for _, s := range p.Rests {
			doubted[fold(s.Key)+"\x00"+fold(s.Value)+"\x00"+fold(given(s.Given))] = s.Unconfirmed
		}
		keys := []M{}
		for _, k := range p.Keys {
			facts := []M{}
			add := func(f Fact, state string) {
				voices := []M{}
				seen := map[string]bool{}
				for _, h := range p.voices(f) {
					id := h.Who + "\x00" + h.SHA + "\x00" + h.Quote + "\x00" + strconv.FormatBool(h.Never) + strconv.FormatBool(h.Ended)
					if seen[id] {
						continue
					}
					seen[id] = true
					title := h.Title
					if title == "" {
						title = h.Who
					}
					voices = append(voices, M{"book": book(h.URL, title), "sha": h.SHA, "who": h.Who, "at": h.At, "value": h.Value,
						"quote": h.Quote, "because": h.Because, "note": h.Note, "never": h.Never, "ended": h.Ended})
					had := map[string]bool{h.SHA: true}
					for _, x := range l.world.again[h.Claim] {
						if !had[x.SHA] {
							had[x.SHA] = true
							voices = append(voices, M{"book": book(h.URL, title), "sha": x.SHA, "who": h.Who, "at": x.At, "value": h.Value,
								"quote": x.Quote, "because": h.Because, "note": h.Note, "never": false, "ended": false})
						}
					}
				}
				facts = append(facts, M{"value": f.Value, "given": f.Given, "state": state, "start": f.Start, "end": f.End, "by": f.By,
					"doubted": doubted[fold(f.Key)+"\x00"+fold(f.Value)+"\x00"+fold(f.Given)], "voices": voices})
			}
			for _, f := range p.open() {
				if fold(f.Key) == fold(k) {
					add(f, map[bool]string{true: "disputed", false: "now"}[f.Disputed])
				}
			}
			for _, f := range p.sealed(k) {
				add(f, "past")
			}
			for _, f := range p.struckOut(k) {
				add(f, "never")
			}
			if len(facts) > 0 {
				keys = append(keys, M{"name": k, "facts": facts})
			}
		}
		for _, x := range p.Pages { // read, though nothing came of it
			if x.State == "read" && x.URL != "" {
				book(x.URL, x.Title)
			}
		}
		answer := []M{}
		for _, a := range p.Answer {
			answer = append(answer, M{"part": a.Part, "text": a.Text, "cites": a.Cites, "worked_out": a.WorkedOut})
		}
		rests := []M{}
		for _, s := range p.Rests {
			rests = append(rests, M{"key": s.Key, "value": s.Value, "given": given(s.Given)})
		}
		shells = append(shells, M{"name": name, "question": p.Question, "stage": p.Stage, "answer": answer, "rests": rests,
			"missing": p.Missing, "keys": keys})
	}
	stacks := []M{}
	for _, id := range order {
		stacks = append(stacks, books[id])
	}
	return M{"seen": l.seen(), "events": l.chain.N, "doing": l.doing, "about": l.about, "said": clean(l.said), "fixed": l.Told != nil, "broken": l.chain.Bad, "lost": l.lost, "shells": shells, "books": stacks}
}
