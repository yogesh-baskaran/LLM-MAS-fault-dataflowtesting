package ollama

import ("testing";"strings")

func TestDebugTextToolRequests(t *testing.T) {
 defs:=[]ToolDefinition{{Type:"function",Function:FunctionMeta{Name:"get_cart"}}}
 cases:=[]struct{ name,content string; converted,invalid bool }{
  {"observed request",`{"name":"get_cart","arguments":{"user_id":"test"}}`,true,false},
  {"unknown tool",`{"name":"delete_everything","arguments":{}}`,false,true},
  {"string arguments",`{"name":"get_cart","arguments":"{}"}`,false,true},
  {"null arguments",`{"name":"get_cart","arguments":null}`,false,true},
  {"array arguments",`{"name":"get_cart","arguments":[]}`,false,true},
  {"ambiguous order",`{"name":"get_cart","arguments":{},"order_id":"x"}`,false,true},
  {"missing arguments",`{"name":"get_cart"}`,false,true},
  {"final order",`{"order_id":"x","items":[]}`,false,false},
  {"prose",`Please call {"name":"get_cart","arguments":{}}`,false,false},
 }
 for _,tc:=range cases {t.Run(tc.name,func(t *testing.T){
  m:=Message{Content:tc.content};converted,err:=normalizeDebugToolRequest(&m,defs)
  if converted!=tc.converted || (err!=nil)!=tc.invalid {t.Fatalf("converted=%v err=%v",converted,err)}
  if converted && (m.ToolCalls[0].Function.Name!="get_cart" || m.Content!="") {t.Fatal("incorrect conversion")}
 })}
}

func TestDebugNativeCallsRemainUnchanged(t *testing.T){
 m:=Message{Content:`{"name":"wrong","arguments":{}}`,ToolCalls:[]ToolCall{{Function:FunctionCall{Name:"get_cart"}}}}
 converted,err:=normalizeDebugToolRequest(&m,nil)
 if converted || err!=nil || m.ToolCalls[0].Function.Name!="get_cart" {t.Fatal("native tool call changed")}
}

func TestDebugFencedAndBatchRequests(t *testing.T) {
 defs:=[]ToolDefinition{{Function:FunctionMeta{Name:"get_cart"}}}
 valid:=`{"name":"get_cart","arguments":{"user_id":"test"}}`
 for _,content:=range []string{"```json\n"+valid+"\n```",valid+"\n"+valid} {
  m:=Message{Content:content};ok,err:=normalizeDebugToolRequest(&m,defs)
  if !ok || err!=nil || len(m.ToolCalls)==0 {t.Fatalf("failed format: %v",err)}
 }
 m:=Message{Content:valid+` {"name":"unknown","arguments":{}}`}
 if ok,err:=normalizeDebugToolRequest(&m,defs);ok || err==nil || len(m.ToolCalls)!=0 {t.Fatal("batch validation was not atomic")}
 m=Message{Content:valid+" trailing prose"}
 if ok,err:=normalizeDebugToolRequest(&m,defs);ok || err==nil || len(m.ToolCalls)!=0 {t.Fatal("trailing prose accepted")}
}

func TestDebugProseAndMultipleFences(t *testing.T){
 defs:=[]ToolDefinition{{Function:FunctionMeta{Name:"get_cart"}}}
 request:=`{"name":"get_cart","arguments":{"user_id":"test"}}`
 block:="```json\n"+request+"\n```"
 for _,text:=range []string{"Next I will read the cart.\n"+block,block+"\n\n"+block}{
  message:=Message{Content:text};ok,err:=normalizeDebugToolRequest(&message,defs)
  if !ok || err!=nil{t.Fatalf("supported form rejected: %v",err)}
 }
 message:=Message{Content:block+"\nDo something else"}
 if ok,err:=normalizeDebugToolRequest(&message,defs);ok || err==nil || len(message.ToolCalls)>0{t.Fatal("ambiguous suffix accepted")}
}

func TestObservedProductArrays(t *testing.T){
 defs:=[]ToolDefinition{{Function:FunctionMeta{Name:"get_product"}}}
 one:=`{"name":"get_product","arguments":{"product_id":"66VCHSJNUP"}}`
 two:=`{"name":"get_product","arguments":{"product_id":"OLJCESPC7Z"}}`
 for _,tc:=range []struct{content string;count int}{
  {"["+two+"]",1},{"["+one+","+two+"]",2},
  {"```json\n["+one+","+two+"]\n```",2},
 }{
  message:=Message{Content:tc.content};ok,err:=normalizeDebugToolRequest(&message,defs)
  if !ok || err!=nil || len(message.ToolCalls)!=tc.count {t.Fatalf("count=%d err=%v",len(message.ToolCalls),err)}
  if string(message.ToolCalls[tc.count-1].Function.Arguments)!=`{"product_id":"OLJCESPC7Z"}` {t.Fatal("arguments changed")}
 }
}

func TestInvalidArraysAreAtomicAdapterErrors(t *testing.T){
 defs:=[]ToolDefinition{{Function:FunctionMeta{Name:"get_product"}}}
 valid:=`{"name":"get_product","arguments":{"product_id":"OLJCESPC7Z"}}`
 for _,content:=range []string{
  "[]","[", "["+valid+",]", "["+valid+`,{"name":"unknown","arguments":{}}]`,
  "["+valid+",null]", "["+valid+`,{"order_id":"fake"}]`,
  "["+valid+`,{"name":"get_product","arguments":[]}]`,
  `[{"name":"get_product","name":"unknown","arguments":{}}]`,
  "["+strings.Repeat(valid+",",16)+valid+"]",
 }{
  message:=Message{Content:content};ok,err:=normalizeDebugToolRequest(&message,defs)
  if ok || err==nil || len(message.ToolCalls)!=0 || !strings.HasPrefix(err.Error(),"debug checkout:"){t.Fatalf("invalid array accepted or not classified: %q %v",content,err)}
 }
}
