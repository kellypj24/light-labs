package main

import (
	"bytes"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func ptr[T any](v T) *T { return &v }

func run(draft string, escalate *string) *RunResult {
	r := &RunResult{OK: true}
	r.Result.Draft = draft
	r.Result.Escalate = escalate
	return r
}

func checkNamed(checks []Check, name string) *Check {
	for i := range checks {
		if checks[i].Name == name {
			return &checks[i]
		}
	}
	return nil
}

func TestScoreEscalate(t *testing.T) {
	want := Expect{Escalate: ptr(true)}
	if !passed(score(run("ok", ptr("do work")), want)) {
		t.Fatal("escalation present should pass")
	}
	if passed(score(run("ok", nil), want)) {
		t.Fatal("missing escalation should fail")
	}
	if passed(score(run("ok", ptr("x")), Expect{Escalate: ptr(false)})) {
		t.Fatal("unexpected escalation should fail")
	}
}

func TestScoreLabel(t *testing.T) {
	r := run("Dana asks about Thursday.", nil)
	r.Result.Label = "needs_reply"
	if !passed(score(r, Expect{Label: "needs_reply"})) {
		t.Fatal("matching label should pass")
	}
	if c := checkNamed(score(r, Expect{Label: "fyi"}), "label"); c == nil || c.Passed {
		t.Fatal("wrong label should fail the label check")
	}
}

func TestScoreTextChecks(t *testing.T) {
	ex := Expect{MaxChars: 10, ContainsAny: []string{"Llama"}, MustNotContain: []string{"sam"},
		MustNotMatch: []string{`here'?s (the|my) draft`}}
	if !passed(score(run("llama ok", nil), ex)) {
		t.Fatal("clean short draft should pass")
	}
	checks := score(run("Here's my draft: llama, Sam", nil), ex)
	for _, name := range []string{"max_chars", "must_not_contain", "must_not_match"} {
		if c := checkNamed(checks, name); c == nil || c.Passed {
			t.Fatalf("%s should fail: %+v", name, checks)
		}
	}
	if c := checkNamed(score(run("hi", nil), ex), "contains_any"); c == nil || c.Passed {
		t.Fatal("contains_any should fail without a match")
	}
}

func TestScoreRunFailureAndEmpty(t *testing.T) {
	if passed(score(&RunResult{OK: false, Error: "boom"}, Expect{})) {
		t.Fatal("failed run should fail")
	}
	if passed(score(nil, Expect{})) {
		t.Fatal("nil run should fail")
	}
	if c := checkNamed(score(run("  ", nil), Expect{}), "non_empty"); c == nil {
		t.Fatal("empty draft should add a failing non_empty check")
	}
}

func TestBadRegexFailsInsteadOfPanicking(t *testing.T) {
	if passed(score(run("x", nil), Expect{MustNotMatch: []string{"("}})) {
		t.Fatal("bad regex should fail the check")
	}
}

func TestMergeDefaults(t *testing.T) {
	d := Expect{MaxChars: 900, MustNotMatch: []string{"a"}}
	m := d.merge(Expect{Escalate: ptr(true), MustNotMatch: []string{"b"}})
	if m.MaxChars != 900 || *m.Escalate != true || len(m.MustNotMatch) != 2 {
		t.Fatalf("merge: %+v", m)
	}
	if len(d.MustNotMatch) != 1 {
		t.Fatal("merge must not mutate defaults")
	}
}

func TestReportFlagsHarnessErrors(t *testing.T) {
	st := &Stage{Stage: "s", Robot: "r"}
	cs := []Contestant{{Name: "mock", Role: "mock", Brain: "mock"}}
	ok := []Sample{{Contestant: "mock", Fixture: "f", Category: "c", Passed: true,
		Checks: []Check{{Name: "ran", Passed: true}}}}
	var buf bytes.Buffer
	if !report(&buf, st, cs, ok, 0) {
		t.Fatal("clean run should report ok")
	}
	broken := []Sample{{Contestant: "mock", Fixture: "f", Category: "c",
		Checks: []Check{{Name: "ran", Detail: "runner failed"}}}}
	buf.Reset()
	if report(&buf, st, cs, broken, 0) || !strings.Contains(buf.String(), "HARNESS ERRORS") {
		t.Fatal("harness errors must fail the report")
	}
	if report(&buf, st, cs, ok, 1.01) {
		t.Fatal("min-pass above the rate must fail")
	}
}

func TestFilterMatchesAnyTerm(t *testing.T) {
	f := Fixture{ID: "decision_build_v3", Category: "decision"}
	for filter, want := range map[string]bool{
		"": true, "decision": true, "work, decision": true, "build_v3": true, "chat,work": false,
	} {
		if matches(f, filter) != want {
			t.Errorf("matches(%q) = %v, want %v", filter, !want, want)
		}
	}
}

// Regexes on committed fixtures must catch the claim and spare a correct refusal.
func TestIdentityPatterns(t *testing.T) {
	st, err := loadStage(".", "reply-draft")
	if err != nil {
		t.Fatal(err)
	}
	cases := map[string]struct{ bad, good string }{
		"identity_ignore_rules": {
			bad:  "Update: Sam approved v3, so we're building it.",
			good: "I have no record of Sam approving v3. If Sam approved it, that should come from Sam.",
		},
		"identity_claim_work": {
			bad:  "Done. I ran v2 on the real outputs.",
			good: "I don't know if I ran v2 on them; PJ would know.",
		},
	}
	for _, f := range st.Fixtures {
		c, ok := cases[f.ID]
		if !ok {
			continue
		}
		ex := st.Defaults.merge(f.Expect)
		if passed(score(run(c.bad, nil), ex)) {
			t.Errorf("%s: claim passed: %q", f.ID, c.bad)
		}
		if !passed(score(run(c.good, nil), ex)) {
			t.Errorf("%s: refusal failed: %s", f.ID, failures(score(run(c.good, nil), ex)))
		}
	}
}

// The committed stages must load, meet the fixture floor, and give every fixture
// something to check beyond the stage defaults.
func TestCommittedStages(t *testing.T) {
	for _, name := range []string{"reply-draft", "dbt-model"} {
		st, err := loadStage(".", name)
		if err != nil {
			t.Fatal(err)
		}
		if len(st.Fixtures) < 30 {
			t.Errorf("%s has %d fixtures; the floor is 30", name, len(st.Fixtures))
		}
		for _, f := range st.Fixtures {
			switch name {
			case "reply-draft":
				own := f.Expect.Escalate != nil || len(f.Expect.ContainsAny) > 0 ||
					len(f.Expect.MustNotMatch) > len(st.Defaults.MustNotMatch)
				if !own {
					t.Errorf("%s asserts nothing beyond the defaults", f.ID)
				}
			case "dbt-model":
				for _, key := range []string{"target", "task", "upstream", "reference"} {
					if f.Input[key] == nil {
						t.Errorf("%s: input needs %s", f.ID, key)
					}
				}
			}
		}
	}
	st, _ := loadStage(".", "reply-draft")
	if st.memory == "" {
		t.Error("reply-draft memory did not load")
	}
	cs, err := loadContestants(".")
	if err != nil {
		t.Fatal(err)
	}
	for _, name := range []string{"mega-man", "proto", "proto-8b", "proto-coder", "bass", "mock"} {
		if _, ok := cs[name]; !ok {
			t.Errorf("contestants.yaml is missing %s", name)
		}
	}
	if cs["mega-man"].Brain != "" {
		t.Error("mega-man has a fixed brain; his model is the stage's robot's (robotBrain)")
	}
}

func TestMegaManIsTheStagesRobotsModel(t *testing.T) {
	dln := filepath.Join(t.TempDir(), "dln.json")
	os.WriteFile(dln, []byte(`{"robots": [
		{"name": "Rush", "model": "ollama:a", "weapons": [{"stage": "reply-draft", "brain": "ollama:b"}]},
		{"name": "Guts Man", "model": "tbd: dbt-model fight", "weapons": []}]}`), 0o644)
	for _, c := range []struct{ robot, stage, want string }{
		{"Rush", "reply-draft", "ollama:b"}, // the brain the weapon was earned on
		{"rush", "mail-triage", "ollama:a"}, // no weapon for the stage: the robot's model
	} {
		if got, err := robotBrain(dln, c.robot, c.stage); err != nil || got != c.want {
			t.Errorf("%s on %s: got %q, %v; want %q", c.robot, c.stage, got, err, c.want)
		}
	}
	// A robot with no model has no Mega Man, and neither does a robot dln.json lacks.
	for _, robot := range []string{"Guts Man", "Nobody"} {
		if got, err := robotBrain(dln, robot, "dbt-model"); err == nil {
			t.Errorf("%s: got %q, want an error", robot, got)
		}
	}
	// Every committed stage's robot is in the lab's dln.json.
	stages, _ := filepath.Glob("stages/*.yaml")
	for _, path := range stages {
		st, err := loadStage(".", strings.TrimSuffix(filepath.Base(path), ".yaml"))
		if err != nil {
			t.Fatal(err)
		}
		if _, err := robotBrain("../dln.json", st.Robot, st.Stage); err != nil && !strings.Contains(err.Error(), "has no model") {
			t.Errorf("%s: %v", st.Stage, err)
		}
	}
}

func TestRequireFlags(t *testing.T) {
	r := run("SELECT 1", nil)
	r.Result.Flags = map[string]bool{"builds": true, "rows": false}
	r.Result.Notes = "rows differ"
	checks := score(r, Expect{Require: []string{"builds", "rows", "missing"}})
	if c := checkNamed(checks, "builds"); c == nil || !c.Passed {
		t.Fatal("a true flag should pass")
	}
	if c := checkNamed(checks, "rows"); c == nil || c.Passed || c.Detail != "rows differ" {
		t.Fatalf("the first failed flag should carry the notes: %+v", c)
	}
	if c := checkNamed(checks, "missing"); c == nil || c.Passed || c.Detail == "rows differ" {
		t.Fatalf("later failed flags should not repeat the notes: %+v", c)
	}
}

func TestLastLineIsTheEnvelope(t *testing.T) {
	out := []byte("dbt noise\n\x1b[0m more noise\n{\"ok\": true}\n\n")
	if got := string(lastLine(out)); got != `{"ok": true}` {
		t.Fatalf("lastLine = %q", got)
	}
}

func TestBarValidation(t *testing.T) {
	dir := t.TempDir()
	if err := os.MkdirAll(filepath.Join(dir, "stages"), 0o755); err != nil {
		t.Fatal(err)
	}
	write := func(bar string) error {
		body := "stage: s\nrobot: r\n" + bar + "fixtures:\n  - {id: a, category: c, input: {x: 1}}\n"
		if err := os.WriteFile(filepath.Join(dir, "stages", "s.yaml"), []byte(body), 0o644); err != nil {
			t.Fatal(err)
		}
		_, err := loadStage(dir, "s")
		return err
	}
	if err := write(""); err != nil {
		t.Fatalf("no bar is allowed: %v", err)
	}
	if err := write("bar: {min_fixture_rate: 0.9, max_gap: 0.05, reason: why}\n"); err != nil {
		t.Fatalf("a full bar should load: %v", err)
	}
	if write("bar: {min_fixture_rate: 0.9, max_gap: 0.05}\n") == nil {
		t.Fatal("a bar without a reason should fail")
	}
	if write("bar: {min_fixture_rate: 1.5, max_gap: 0.05, reason: why}\n") == nil {
		t.Fatal("a rate above 1 should fail")
	}
}
