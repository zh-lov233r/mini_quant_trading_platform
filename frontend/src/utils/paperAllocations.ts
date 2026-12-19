export function allocationPercentInput(ratio:number):string{
 return String(Math.round(ratio*10000)/100);
}
export function allocationRatioFromInput(input:string,original:number):number{
 return input===allocationPercentInput(original)?original:Number(input)/100;
}
