package tools
import("testing";"encoding/json")
func TestDebugNormalizationPreservesStrings(t *testing.T){
 input:=`{"street_address":"1 Test Street","card_number":"4111111111111111","items":[{"product_id":"66VCHSJNUP","quantity":"2"}],"zip_code":"12345"}`
 output,err:=normalizeJSON(input);if err!=nil{t.Fatal(err)}
 var got struct{Street string `json:"street_address"`;Card string `json:"card_number"`;Items []struct{ID string `json:"product_id"`;Quantity int `json:"quantity"`};Zip int `json:"zip_code"`}
 if err=json.Unmarshal([]byte(output),&got);err!=nil{t.Fatal(err)}
 if got.Street!="1 Test Street" || got.Card!="4111111111111111" || got.Items[0].ID!="66VCHSJNUP" || got.Items[0].Quantity!=2 || got.Zip!=12345{t.Fatal("field changed incorrectly")}
}
func TestDebugNormalizationRejectsNumericPrefixes(t *testing.T){
 if _,err:=normalizeJSON(`{"quantity":"2 products"}`);err==nil{t.Fatal("partial number accepted")}
}
