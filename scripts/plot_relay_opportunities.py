"""Plot the independent direct ceiling alongside delivered counts (reference payload)."""
import argparse
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import pandas as pd

if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('summary',type=Path)
    p.add_argument('output',type=Path)
    args=p.parse_args()
    d=pd.read_csv(args.summary).query("mode == 'shared' and policy == 'racs'").set_index(['case','profile','isl'])
    fig,axes=plt.subplots(1,2,figsize=(7.1,2.55),sharey=True)
    for ax,case,title in zip(axes,('three','twenty'),('Three satellites','Twenty satellites')):
        for x,profile in enumerate([0.,.1]):
            off,on=[d.loc[(case,profile,i)] for i in [0,1]]
            assert off.completed==off.direct_ceiling
            ax.bar(x,off.completed,color='#33748b',width=.55,label='Direct-only completions' if x==0 else None)
            ax.bar(x,on.completed-off.completed,bottom=off.completed,color='#d89a48',width=.55,
                   label='Gained; no direct route' if x==0 else None)
            ax.plot([x-.34,x+.34],[off.imageable]*2,color='#242424',ls='--',lw=1,
                    label='Capture-feasible requests' if x==0 else None)
            ax.text(x,off.completed/2,str(off.completed),ha='center',va='center',color='white',fontsize=9)
            if on.necessary:
                ax.text(x,off.completed+on.necessary/2,'+'+str(on.necessary),ha='center',va='center',fontsize=8)
        ax.set(xticks=[0,1],xticklabels=['Original','Modified'],ylim=(0,105),xlim=(-.65,1.65),title=title)
        ax.spines[['top','right']].set_visible(False)
    axes[0].set_ylabel('Requests out of 100')
    fig.legend(*axes[1].get_legend_handles_labels(),loc='lower center',ncol=3,frameon=False,fontsize=8)
    fig.tight_layout(rect=(0,.12,1,1))
    fig.savefig(args.output,bbox_inches='tight')
