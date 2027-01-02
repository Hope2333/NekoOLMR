package ctrlapi

import (
	"net/http"

	"neko-olmr/go/internal/about"
)

func (s *Server) handleAbout(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, http.StatusOK, about.Info(""))
}
