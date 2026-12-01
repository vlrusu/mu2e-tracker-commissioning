from pathlib import Path
import ROOT as R,json,csv
R.gROOT.SetBatch(True);R.gStyle.SetOptStat(0)
p=Path(__file__).resolve().parent
f=R.TFile.Open(str(p/'../reconstruction/run125686_ntuple.root'));t=f.Get('MakeDigiNtuple/digis');t.SetEstimate(1 + sum(int(row['SH_edep_gt_0p0005']) for row in csv.DictReader((p/'panel_counts.csv').open())))
n=t.Draw('sh.mnid:sh.sid','sh.edep>0.0005','goff');assert n>=0 and n<t.GetEstimate()
mapping={}
for i in range(n):
 mn,sid=int(t.GetV1()[i]),int(t.GetV2()[i]);plane,panel=(sid>>10)&63,(sid>>7)&7;key=(plane,panel)
 assert key not in mapping or mapping[key]==mn
 mapping[key]=mn
src=R.TFile.Open(str(p/'occupancy.root'));h=src.Get('map').Clone('labeled_map');h.SetDirectory(0)
h.SetTitle('Run 125686 / closed-file snapshot: SH edep > 0.0005 MeV;Offline straw within plane (panel #times 96 + straw);Offline plane;Hits')
h.GetYaxis().SetNdivisions(36);h.GetYaxis().SetLabelSize(.025)
c=R.TCanvas('mnmap','',1900,1300);c.SetRightMargin(.14);c.SetLeftMargin(.08);c.SetBottomMargin(.1)
keep=[]
for capped in [False,True]:
 c.Clear();c.SetLogz(not capped);h.SetMinimum(0 if capped else 1);h.SetMaximum(500 if capped else -1111);h.Draw('COLZ');keep=[]
 if capped:
  for x in range(1,577):
   for y in range(1,37):
    if h.GetBinContent(x,y)>500:
     box=R.TBox(x-1.5,y-1.5,x-.5,y-.5);box.SetFillColor(R.kRed);box.SetLineColor(R.kRed);box.Draw();keep.append(box)
 for x in [95.5,191.5,287.5,383.5,479.5]:
  line=R.TLine(x,-.5,x,35.5);line.SetLineColor(R.kGray+1);line.SetLineStyle(3);line.Draw();keep.append(line)
 for (plane,panel),mn in mapping.items():
  label=R.TPaveText(panel*96+25,plane-.32,panel*96+71,plane+.32,'NB');label.SetFillStyle(0);label.SetBorderSize(0);label.SetTextFont(62);label.SetTextSize(.014);label.AddText(f'MN{mn}');label.Draw();keep.append(label)
 name='straw_occupancy_map_MN_labeled'+('_linear_cap500_red' if capped else '')
 for ext in ['png','pdf']:c.SaveAs(str(p/(name+'.'+ext)))
(p/'map_MN_labels.json').write_text(json.dumps([dict(plane=k[0],panel=k[1],mnid=v) for k,v in sorted(mapping.items())],indent=2))
print('Labeled',len(mapping),'panels with >=1 hit above cut')
