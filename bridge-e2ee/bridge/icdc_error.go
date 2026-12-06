package bridge

import (
	"fmt"
	"regexp"
	"strings"
)

var (
	icdcHTTPStatusPattern  = regexp.MustCompile(`unexpected status code (\d{3})`)
	icdcInnerStatusPattern = regexp.MustCompile(`non-200 inner status (-?\d+)`)
)

// annotateICDCError puts a short, secret-free label in front of an E2EE device
// registration (ICDC) error: the stage, and the HTTP status Facebook answered with or
// the kind of failure. The parent's log redaction drops everything after
// "failed to fetch ICDC metadata:", because "metadata:" ends with the sensitive key
// "data:". Without this label every ICDC failure looked the same in the logs. On
// 2026-12-06 that hid whether Facebook rejected registrations from a server IP.
// The label carries only fixed words and numbers, and the original error stays
// wrapped for errors.Is and classification.
func annotateICDCError(err error) error {
	if err == nil {
		return nil
	}
	text := err.Error()
	stage := "register"
	if strings.Contains(text, "failed to fetch ICDC metadata") {
		stage = "fetch"
	}
	label := "icdc_stage=" + stage
	switch {
	case icdcHTTPStatusPattern.MatchString(text):
		label += " icdc_http_status=" + icdcHTTPStatusPattern.FindStringSubmatch(text)[1]
	case icdcInnerStatusPattern.MatchString(text):
		label += " icdc_inner_status=" + icdcInnerStatusPattern.FindStringSubmatch(text)[1]
	case strings.Contains(text, "failed to send request"):
		label += " icdc_error=network"
	case strings.Contains(text, "failed to read response body"):
		label += " icdc_error=read"
	case strings.Contains(text, "failed to unmarshal response"):
		label += " icdc_error=bad_response"
	case strings.Contains(text, "failed to decode device identities"):
		label += " icdc_error=bad_identities"
	case strings.Contains(text, "failed to prepare request"):
		label += " icdc_error=prepare"
	default:
		label += " icdc_error=other"
	}
	return fmt.Errorf("%s: %w", label, err)
}
