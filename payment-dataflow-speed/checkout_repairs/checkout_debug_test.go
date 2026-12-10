package agent

import (
 "context"
 "fmt"
 "net/http"
 "net/http/httptest"
 "os"
 "strings"
 "testing"
 pb "checkoutservice-agent/genproto"
 "checkoutservice-agent/ollama"
 "checkoutservice-agent/tools"
 "github.com/sirupsen/logrus"
 "google.golang.org/grpc/codes"
 "google.golang.org/grpc/status"
)

type emptyDebugCart struct{}
func (emptyDebugCart) Name() string { return "get_cart" }
func (emptyDebugCart) Definition() ollama.ToolDefinition { return ollama.ToolDefinition{} }
func (emptyDebugCart) Execute(context.Context,string)(string,error) { return `{"items":[]}`,nil }

func TestDebugRejectsPrematureFinalAndMasksCredentials(t *testing.T) {
 old, _ := os.Getwd(); if err:=os.Chdir(t.TempDir());err!=nil{t.Fatal(err)};defer os.Chdir(old)
 server:=httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter,r *http.Request){
  w.Header().Set("Content-Type","application/json")
  fmt.Fprint(w,`{"message":{"role":"assistant","content":"{\"order_id\":\"4111111111111111\",\"cvv\":123}"},"done":true}`)
 }));defer server.Close()
 a:=&CheckoutAgent{llm:ollama.New(server.URL,"synthetic"),log:logrus.New()}
 _,err:=a.PlaceOrder(context.Background(),&pb.PlaceOrderRequest{Address:&pb.Address{},CreditCard:&pb.CreditCardInfo{}})
 if status.Code(err)!=codes.FailedPrecondition {t.Fatalf("expected premature-final rejection, got %v",err)}
 data,err:=os.ReadFile("checkout-llm-diagnostics.jsonl");if err!=nil{t.Fatal(err)}
 if strings.Contains(string(data),"4111111111111111") || strings.Contains(string(data),"123") {t.Fatal("credential digits leaked")}
 if !strings.Contains(string(data),"response_digits_masked") {t.Fatal("missing response diagnostic")}
}

func TestDebugRejectsEmptyCartBeforePayment(t *testing.T) {
 old,_:=os.Getwd();if err:=os.Chdir(t.TempDir());err!=nil{t.Fatal(err)};defer os.Chdir(old)
 server:=httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter,r *http.Request){
  w.Header().Set("Content-Type","application/json")
  fmt.Fprint(w,`{"message":{"role":"assistant","tool_calls":[{"function":{"name":"get_cart","arguments":{"user_id":"test"}}}]},"done":true}`)
 }));defer server.Close()
 a:=&CheckoutAgent{llm:ollama.New(server.URL,"synthetic"),log:logrus.New(),tools:map[string]tools.Tool{"get_cart":emptyDebugCart{}}}
 _,err:=a.PlaceOrder(context.Background(),&pb.PlaceOrderRequest{Address:&pb.Address{},CreditCard:&pb.CreditCardInfo{}})
 if status.Code(err)!=codes.InvalidArgument {t.Fatalf("expected empty-cart rejection, got %v",err)}
}

func TestDebugTextRequestExecutesCartTool(t *testing.T) {
 old,_:=os.Getwd();if err:=os.Chdir(t.TempDir());err!=nil{t.Fatal(err)};defer os.Chdir(old)
 server:=httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter,r *http.Request){
  w.Header().Set("Content-Type","application/json")
  fmt.Fprint(w,`{"message":{"role":"assistant","content":"{\"name\":\"get_cart\",\"arguments\":{\"user_id\":\"test\"}}"},"done":true}`)
 }));defer server.Close()
 a:=&CheckoutAgent{llm:ollama.New(server.URL,"synthetic"),log:logrus.New(),tools:map[string]tools.Tool{"get_cart":emptyDebugCart{}},defs:[]ollama.ToolDefinition{{Type:"function",Function:ollama.FunctionMeta{Name:"get_cart"}}}}
 _,err:=a.PlaceOrder(context.Background(),&pb.PlaceOrderRequest{Address:&pb.Address{},CreditCard:&pb.CreditCardInfo{}})
 if status.Code(err)!=codes.InvalidArgument {t.Fatalf("text request did not reach cart tool: %v",err)}
}

func TestDebugEmptyResponseHasBoundedRetries(t *testing.T) {
 old,_:=os.Getwd();if err:=os.Chdir(t.TempDir());err!=nil{t.Fatal(err)};defer os.Chdir(old)
 count:=0
 server:=httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter,r *http.Request){
  count++;w.Header().Set("Content-Type","application/json")
  fmt.Fprint(w,`{"message":{"role":"assistant","content":""},"done":true}`)
 }));defer server.Close()
 a:=&CheckoutAgent{llm:ollama.New(server.URL,"synthetic"),log:logrus.New()}
 _,err:=a.PlaceOrder(context.Background(),&pb.PlaceOrderRequest{Address:&pb.Address{},CreditCard:&pb.CreditCardInfo{}})
 if status.Code(err)!=codes.FailedPrecondition || count!=3 {t.Fatalf("unbounded or wrong retry: count=%d error=%v",count,err)}
}

func TestDebugFormatRecoveryReachesCart(t *testing.T){
 old,_:=os.Getwd();if err:=os.Chdir(t.TempDir());err!=nil{t.Fatal(err)};defer os.Chdir(old)
 count:=0
 server:=httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter,r *http.Request){
  count++;w.Header().Set("Content-Type","application/json")
  if count==1 {fmt.Fprint(w,`{"message":{"role":"assistant","content":"{\"name\":\"get_cart\",\"arguments\":{}} trailing"},"done":true}`);return}
  fmt.Fprint(w,`{"message":{"role":"assistant","content":"{\"name\":\"get_cart\",\"arguments\":{\"user_id\":\"test\"}}"},"done":true}`)
 }));defer server.Close()
 a:=&CheckoutAgent{llm:ollama.New(server.URL,"synthetic"),log:logrus.New(),tools:map[string]tools.Tool{"get_cart":emptyDebugCart{}},defs:[]ollama.ToolDefinition{{Function:ollama.FunctionMeta{Name:"get_cart"}}}}
 _,err:=a.PlaceOrder(context.Background(),&pb.PlaceOrderRequest{Address:&pb.Address{},CreditCard:&pb.CreditCardInfo{}})
 if count!=2 || status.Code(err)!=codes.InvalidArgument {t.Fatalf("recovery count=%d error=%v",count,err)}
}

func TestDebugDependentBatchNeverExecutes(t *testing.T){
 old,_:=os.Getwd();if err:=os.Chdir(t.TempDir());err!=nil{t.Fatal(err)};defer os.Chdir(old)
 count:=0
 server:=httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter,r *http.Request){
  count++;w.Header().Set("Content-Type","application/json")
  fmt.Fprint(w,`{"message":{"role":"assistant","tool_calls":[{"function":{"name":"charge_card","arguments":{}}},{"function":{"name":"ship_order","arguments":{}}}]},"done":true}`)
 }));defer server.Close()
 a:=&CheckoutAgent{llm:ollama.New(server.URL,"synthetic"),log:logrus.New()}
 _,err:=a.PlaceOrder(context.Background(),&pb.PlaceOrderRequest{Address:&pb.Address{},CreditCard:&pb.CreditCardInfo{}})
 if count!=4 || status.Code(err)!=codes.FailedPrecondition {t.Fatalf("batch count=%d error=%v",count,err)}
}

type nonemptyDebugCart struct{}
func (nonemptyDebugCart) Name() string{return "get_cart"}
func (nonemptyDebugCart) Definition() ollama.ToolDefinition{return ollama.ToolDefinition{}}
func (nonemptyDebugCart) Execute(context.Context,string)(string,error){return `{"items":[{"product_id":"p","quantity":1}]}`,nil}
func TestDebugSuccessfulToolResetsEmptyBudget(t *testing.T){
 old,_:=os.Getwd();if err:=os.Chdir(t.TempDir());err!=nil{t.Fatal(err)};defer os.Chdir(old)
 count:=0
 server:=httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter,r *http.Request){
  count++;w.Header().Set("Content-Type","application/json")
  if count==2 || count==4 || count==6 {fmt.Fprint(w,`{"message":{"role":"assistant","tool_calls":[{"function":{"name":"get_cart","arguments":{"user_id":"test"}}}]},"done":true}`);return}
  fmt.Fprint(w,`{"message":{"role":"assistant","content":""},"done":true}`)
 }));defer server.Close()
 a:=&CheckoutAgent{llm:ollama.New(server.URL,"synthetic"),log:logrus.New(),tools:map[string]tools.Tool{"get_cart":nonemptyDebugCart{}}}
 _,err:=a.PlaceOrder(context.Background(),&pb.PlaceOrderRequest{Address:&pb.Address{},CreditCard:&pb.CreditCardInfo{}})
 if count!=9 || status.Code(err)!=codes.FailedPrecondition {t.Fatalf("reset count=%d error=%v",count,err)}
}

type stageDebugTool struct {name,result string;calls *int}
func (s stageDebugTool) Name()string{return s.name}
func (s stageDebugTool) Definition()ollama.ToolDefinition{return ollama.ToolDefinition{}}
func (s stageDebugTool) Execute(context.Context,string)(string,error){*s.calls++;return s.result,nil}
func TestDebugProgressResetsLocalCorrectionBudget(t *testing.T){
 old,_:=os.Getwd();if err:=os.Chdir(t.TempDir());err!=nil{t.Fatal(err)};defer os.Chdir(old)
 requests:=0;executions:=0
 names:=[]string{"get_cart","get_product","quote_shipping","charge_card"}
 server:=httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter,r *http.Request){
  requests++;w.Header().Set("Content-Type","application/json")
  if requests<=8 && requests%2==0 {fmt.Fprintf(w,`{"message":{"role":"assistant","tool_calls":[{"function":{"name":%q,"arguments":{}}}]},"done":true}`,names[requests/2-1]);return}
  fmt.Fprint(w,`{"message":{"role":"assistant","content":"{}"},"done":true}`)
 }));defer server.Close()
 a:=&CheckoutAgent{llm:ollama.New(server.URL,"synthetic"),log:logrus.New(),tools:map[string]tools.Tool{}}
 for _,name:=range names {
  result:=`{}`;if name=="get_cart"{result=`{"items":[{"product_id":"p","quantity":1}]}`};if name=="get_product"{result=`{"id":"p"}`}
  a.tools[name]=stageDebugTool{name,result,&executions}
 }
 _,err:=a.PlaceOrder(context.Background(),&pb.PlaceOrderRequest{Address:&pb.Address{},CreditCard:&pb.CreditCardInfo{}})
 if executions!=4 || status.Code(err)!=codes.FailedPrecondition || requests>20 {t.Fatalf("executions=%d requests=%d error=%v",executions,requests,err)}
}
func TestDebugMissingCartClearFeedback(t *testing.T){
 done:=map[string]bool{}
 for _,name:=range []string{"get_cart","get_product","quote_shipping","charge_card","ship_order","send_order_confirmation"}{done[name]=true}
 hint:=debugNextHint(done,[]ollama.ToolDefinition{{Function:ollama.FunctionMeta{Name:"empty_cart",Parameters:map[string]any{"required":[]string{"user_id"}}}}},"test-user")
 if !strings.Contains(hint,"Next missing operation: empty_cart") || !strings.Contains(hint,`Set user_id to "test-user"`) {t.Fatal(hint)}
}

func TestRepairedCheckoutRequiresEveryProductLookup(t *testing.T){
 old,_:=os.Getwd();if err:=os.Chdir(t.TempDir());err!=nil{t.Fatal(err)};defer os.Chdir(old)
 requests:=0;executions:=0
 names:=[]string{"get_cart","get_product","quote_shipping"}
 server:=httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter,r *http.Request){
  w.Header().Set("Content-Type","application/json")
  name:=names[requests];requests++
  fmt.Fprintf(w,`{"message":{"role":"assistant","tool_calls":[{"function":{"name":%q,"arguments":{}}}]},"done":true}`,name)
 }));defer server.Close()
 a:=&CheckoutAgent{llm:ollama.New(server.URL,"synthetic"),log:logrus.New(),tools:map[string]tools.Tool{}}
 a.tools["get_cart"]=stageDebugTool{"get_cart",`{"items":[{"product_id":"a","quantity":1},{"product_id":"b","quantity":1}]}`,&executions}
 a.tools["get_product"]=stageDebugTool{"get_product",`{"id":"a"}`,&executions}
 a.tools["quote_shipping"]=stageDebugTool{"quote_shipping",`{}`,&executions}
 _,err:=a.PlaceOrder(context.Background(),&pb.PlaceOrderRequest{Address:&pb.Address{},CreditCard:&pb.CreditCardInfo{}})
 if executions!=2 || status.Code(err)!=codes.FailedPrecondition || !strings.Contains(err.Error(),"missing product lookup b"){t.Fatalf("executions=%d error=%v",executions,err)}
}
