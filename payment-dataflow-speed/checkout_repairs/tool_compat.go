package ollama

import (
 "encoding/json"
 "fmt"
 "bytes"
 "strings"
 "io"
)

// Accept only the exact textual request shape observed in the SPEED diagnostics.
// Never extract snippets from prose, invent arguments, or override native calls.
func normalizeDebugToolRequest(message *Message, definitions []ToolDefinition) (bool,error) {
 if len(message.ToolCalls)>0 { return false,nil }
 content:=strings.TrimSpace(message.Content)
 if strings.Contains(content,"```") {
  blocks:=[]string{}
  remaining:=content
  first:=true
  for strings.Contains(remaining,"```") {
   start:=strings.Index(remaining,"```")
   prefix:=strings.TrimSpace(remaining[:start])
   // Allow introductory prose only; reject competing JSON or text between blocks.
   if (!first && prefix!="") || strings.ContainsAny(prefix,"{}[]") {return false,fmt.Errorf("debug checkout: ambiguous text outside tool blocks")}
   rest:=remaining[start+3:];newline:=strings.IndexByte(rest,'\n')
   if newline<0 {return false,fmt.Errorf("debug checkout: incomplete code fence")}
   language:=strings.TrimSpace(rest[:newline]);if language!="" && language!="json" {return false,fmt.Errorf("debug checkout: unsupported code fence")}
   rest=rest[newline+1:];close:=strings.Index(rest,"```")
   if close<0 {return false,fmt.Errorf("debug checkout: incomplete code fence")}
   blocks=append(blocks,strings.TrimSpace(rest[:close]));remaining=rest[close+3:];first=false
  }
  if strings.TrimSpace(remaining)!="" {return false,fmt.Errorf("debug checkout: trailing text after tool blocks")}
  content=strings.Join(blocks,"\n")
 }
 decoder:=json.NewDecoder(strings.NewReader(content))
 objects:=[]json.RawMessage{}
 arraySeen:=false
 for {
  var value json.RawMessage
  err:=decoder.Decode(&value)
  if err==io.EOF {break}
  if err!=nil {
   if len(objects)>0 || strings.HasPrefix(content,"[") {return false,fmt.Errorf("debug checkout: malformed tool response JSON")}
   return false,nil
  }
  value=bytes.TrimSpace(value)
  if len(value)>0 && value[0]=='[' {
   arraySeen=true
   var batch []json.RawMessage
   if json.Unmarshal(value,&batch)!=nil || len(batch)==0 {return false,fmt.Errorf("debug checkout: invalid or empty tool request array")}
   objects=append(objects,batch...)
  } else {objects=append(objects,value)}
  if len(objects)>16 {return false,fmt.Errorf("debug checkout: too many textual tool calls")}
 }
 calls:=[]ToolCall{}
 for _,object:=range objects {
 fields,err:=debugToolObject(object)
 if err!=nil {return false,fmt.Errorf("debug checkout: tool request must be an unambiguous object")}
 _,named:=fields["name"]; _,argsPresent:=fields["arguments"]
 if !named && !argsPresent { if arraySeen || len(objects)>1 { return false,fmt.Errorf("debug checkout: mixed tools and final order") };return false,nil } // A final order is not a tool request.
 if len(fields)!=2 || !named || !argsPresent { return false,fmt.Errorf("debug checkout: ambiguous textual tool request") }
 var name string
 if err:=json.Unmarshal(fields["name"],&name);err!=nil || name=="" { return false,fmt.Errorf("debug checkout: invalid textual tool name") }
 known:=false
 for _,definition:=range definitions { if definition.Function.Name==name { known=true;break } }
 if !known { return false,fmt.Errorf("debug checkout: textual tool is not registered: %s",name) }
 raw:=bytes.TrimSpace(fields["arguments"])
 arguments,argsErr:=debugToolObject(raw)
 if argsErr!=nil || arguments==nil {
  return false,fmt.Errorf("debug checkout: textual tool arguments must be an object")
 }
 calls=append(calls,ToolCall{ID:fmt.Sprintf("debug-text-call-%d",len(calls)),Type:"function",Function:FunctionCall{Name:name,Arguments:raw}})
 if len(calls)>16 {return false,fmt.Errorf("debug checkout: too many textual tool calls")}
 }
 if len(calls)==0 {return false,nil}
 message.ToolCalls=calls
 message.Content=""
 return true,nil
}

// Reject duplicate keys instead of silently choosing one interpretation.
func debugToolObject(raw []byte)(map[string]json.RawMessage,error){
 decoder:=json.NewDecoder(bytes.NewReader(raw))
 token,err:=decoder.Token();if err!=nil || token!=json.Delim('{'){return nil,fmt.Errorf("not an object")}
 fields:=map[string]json.RawMessage{}
 for decoder.More(){
  token,err=decoder.Token();if err!=nil{return nil,err}
  key,ok:=token.(string);if !ok{return nil,fmt.Errorf("invalid key")}
  if _,exists:=fields[key];exists{return nil,fmt.Errorf("duplicate key")}
  var value json.RawMessage;if err=decoder.Decode(&value);err!=nil{return nil,err};fields[key]=value
 }
 if _,err=decoder.Token();err!=nil{return nil,err}
 var trailing any;if decoder.Decode(&trailing)!=io.EOF{return nil,fmt.Errorf("trailing object data")}
 return fields,nil
}
