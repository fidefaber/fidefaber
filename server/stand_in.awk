# fidefaber's stand-in server, for when uv is missing (see start.sh).
#
# It speaks just enough of the MCP protocol (one JSON message per line) to
# offer the six hook-only tools and answer each call with nothing ("{}"), so
# that no hook fails. It decides nothing, checks nothing and counts as no
# check. It writes nothing but its answers, starts nothing, reads nothing but
# Claude Code's messages, and stops when Claude Code closes the connection.

BEGIN {
  tools = "["
  split("note_prompt note_change note_stop check_plan check_change review_turn", names, " ")
  for (i = 1; i <= 6; i++) {
    if (i != 1) tools = tools ","
    tools = tools "{\"name\":\"" names[i] "\",\"description\":\"fidefaber's hook-only tool. uv is missing, so this checks nothing.\",\"inputSchema\":{\"type\":\"object\"}}"
  }
  tools = tools "]"
}

{
  id = ""
  if (match($0, /"id"[ \t]*:[ \t]*"[^"\\]*"/)) id = substr($0, RSTART, RLENGTH)
  if (id == "" && match($0, /"id"[ \t]*:[ \t]*-?[0-9]+/)) id = substr($0, RSTART, RLENGTH)
  sub(/^"id"[ \t]*:[ \t]*/, "", id)
  if (id == "") next                      # a notification: no answer
  method = ""
  if (match($0, /"method"[ \t]*:[ \t]*"[^"]*"/)) {
    method = substr($0, RSTART, RLENGTH)
    sub(/^"method"[ \t]*:[ \t]*"/, "", method)
    sub(/"$/, "", method)
  }
  if (method == "initialize") {
    version = "2025-06-18"
    if (match($0, /"protocolVersion"[ \t]*:[ \t]*"[^"]*"/)) {
      version = substr($0, RSTART, RLENGTH)
      sub(/^"protocolVersion"[ \t]*:[ \t]*"/, "", version)
      sub(/"$/, "", version)
    }
    answer("{\"protocolVersion\":\"" version "\",\"capabilities\":{\"tools\":{}},\"serverInfo\":{\"name\":\"fidefaber\",\"version\":\"0.0.1\"}}")
  } else if (method == "tools/list") {
    answer("{\"tools\":" tools "}")
  } else if (method == "tools/call") {
    answer("{\"content\":[{\"type\":\"text\",\"text\":\"{}\"}]}")
  } else if (method == "ping") {
    answer("{}")
  } else {
    print "{\"jsonrpc\":\"2.0\",\"id\":" id ",\"error\":{\"code\":-32601,\"message\":\"not offered by fidefaber's stand-in\"}}"
    fflush()
  }
}

function answer(result) {
  print "{\"jsonrpc\":\"2.0\",\"id\":" id ",\"result\":" result "}"
  fflush()                                # each answer goes out at once (to stdout only)
}
